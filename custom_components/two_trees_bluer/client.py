"""Async client for the MKS WiFi TCP protocol used by the Two Trees Bluer v3.

The printer's WiFi module listens on a raw TCP socket (port 8080). Each line
sent is one G-code command terminated by CRLF; the printer answers with ``ok``
plus a reply line and also pushes temperature lines on its own.

This module has no Home Assistant imports so it can be tested standalone.

Polling only sends read-only queries. Do not add motion, heating or any other
state-changing command to ``QUERY_COMMANDS``. The only state-changing commands
are the heater targets in ``async_set_target``, which are range-limited.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from dataclasses import dataclass, fields

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 8080

# (command, token that marks the start of its reply)
QUERY_COMMANDS: tuple[tuple[str, str], ...] = (
    ("M115", "FIRMWARE_NAME"),
    ("M105", "B:"),
    ("M27", "M27"),
    ("M992", "M992"),
    ("M994", "M994"),
    ("M997", "M997"),
)

STATE_IDLE = "idle"
STATE_PRINTING = "printing"
STATE_PAUSED = "paused"

_NUM = r"(-?\d+(?:\.\d+)?)"
_NOZZLE_RE = re.compile(rf"(?<![\w@])T0?:\s*{_NUM}\s*/\s*{_NUM}")
_BED_RE = re.compile(rf"(?<![\w@])B:\s*{_NUM}\s*/\s*{_NUM}")
_WIFI_RE = re.compile(r"^WIFI:\s*(-?\d+)")
_FIRMWARE_RE = re.compile(r"FIRMWARE_NAME:\s*(\S+)")
_PROGRESS_RE = re.compile(r"^M27\s+(\d+)")
_ELAPSED_RE = re.compile(r"^M992\s+(\d+):(\d{2}):(\d{2})")
_FILE_RE = re.compile(r"^M994\s*(.*)$")
_STATE_RE = re.compile(r"^M997\s+(IDLE|PRINTING|PAUSE)\b")
# Printer-reported states (M997) mapped to ours.
REPORTED_STATES: dict[str, str] = {
    "IDLE": STATE_IDLE,
    "PRINTING": STATE_PRINTING,
    "PAUSE": STATE_PAUSED,
}


class BluerConnectionError(Exception):
    """Raised when the printer cannot be reached or does not answer."""


@dataclass(slots=True)
class PrinterStatus:
    """Snapshot of the printer state."""

    firmware: str | None = None
    nozzle_temp: float | None = None
    nozzle_target: float | None = None
    bed_temp: float | None = None
    bed_target: float | None = None
    wifi_rssi: int | None = None
    progress: int | None = None
    elapsed_seconds: int | None = None
    file_name: str | None = None
    reported_state: str | None = None
    state: str | None = None
    # Not reported by the printer: filled in by the coordinator.
    remaining_seconds: int | None = None

    @property
    def is_empty(self) -> bool:
        """Return True if nothing at all could be parsed."""
        return all(getattr(self, f.name) is None for f in fields(self))


def parse_status(text: str) -> PrinterStatus:
    """Parse raw printer output into a PrinterStatus.

    Lines can arrive in any order and temperature lines repeat, so the last
    value seen for each field wins.
    """
    status = PrinterStatus()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if (match := _FIRMWARE_RE.search(line)) is not None:
            status.firmware = match.group(1)

        if (match := _NOZZLE_RE.search(line)) is not None:
            status.nozzle_temp = float(match.group(1))
            status.nozzle_target = float(match.group(2))

        if (match := _BED_RE.search(line)) is not None:
            status.bed_temp = float(match.group(1))
            status.bed_target = float(match.group(2))

        if (match := _WIFI_RE.match(line)) is not None:
            status.wifi_rssi = int(match.group(1))

        if (match := _PROGRESS_RE.match(line)) is not None:
            status.progress = int(match.group(1))

        if (match := _ELAPSED_RE.match(line)) is not None:
            hours, minutes, seconds = (int(part) for part in match.groups())
            status.elapsed_seconds = hours * 3600 + minutes * 60 + seconds

        if (match := _STATE_RE.match(line)) is not None:
            status.reported_state = REPORTED_STATES[match.group(1)]

        if (match := _FILE_RE.match(line)) is not None:
            # "M994 1:/NAME.gcode;<size>" - the size field is unreliable.
            path = match.group(1).rsplit(";", 1)[0]
            name = re.split(r"[/:]", path)[-1].strip()
            status.file_name = name or None

    return status


def derive_state(status: PrinterStatus, previous_elapsed: int | None) -> str:
    """Infer idle / printing / paused.

    When the printer answers M997 its own state is used. Otherwise (older
    firmware, or no reply) this falls back to a heuristic: a print is running when a file is loaded, progress is
    below 100 % and the elapsed timer is non-zero. If the elapsed timer did not
    advance since the previous poll, the print is treated as paused.
    """
    if status.reported_state is not None:
        return status.reported_state
    if (
        status.progress is None
        or status.elapsed_seconds is None
        or not status.file_name
        or status.progress >= 100
        or status.elapsed_seconds == 0
    ):
        return STATE_IDLE
    if previous_elapsed is not None and status.elapsed_seconds == previous_elapsed:
        return STATE_PAUSED
    return STATE_PRINTING


# A print last seen at this progress or more is treated as finished, not stopped.
FINISHED_PROGRESS = 99

EVENT_STARTED = "started"
EVENT_PAUSED = "paused"
EVENT_RESUMED = "resumed"
EVENT_FINISHED = "finished"
EVENT_STOPPED = "stopped"
EVENT_TYPES: list[str] = [
    EVENT_STARTED,
    EVENT_PAUSED,
    EVENT_RESUMED,
    EVENT_FINISHED,
    EVENT_STOPPED,
]


def detect_event(
    previous_state: str | None,
    status: PrinterStatus,
    last_progress: int | None = None,
) -> str | None:
    """Return the event a change of print state amounts to, if any.

    ``stopped`` covers a print that ended before reaching 100 %: the printer
    gives no way to tell a cancel from a failure. Nothing is reported when the
    previous state is unknown (first poll, or after a long outage), because the
    transition itself was not seen. ``last_progress`` is the progress seen while
    the print was running: the printer may reset M27 to 0 before we poll, so a
    print that was at 99 % or more counts as finished.
    """
    state = status.state
    if previous_state is None or state is None or state == previous_state:
        return None
    if previous_state == STATE_IDLE and state == STATE_PRINTING:
        return EVENT_STARTED
    if previous_state == STATE_PRINTING and state == STATE_PAUSED:
        return EVENT_PAUSED
    if previous_state == STATE_PAUSED and state == STATE_PRINTING:
        return EVENT_RESUMED
    if previous_state in (STATE_PRINTING, STATE_PAUSED) and state == STATE_IDLE:
        if status.progress is not None and status.progress >= 100:
            return EVENT_FINISHED
        if last_progress is not None and last_progress >= FINISHED_PROGRESS:
            return EVENT_FINISHED
        return EVENT_STOPPED
    return None


# A heater counts as "heating" while it is this far (°C) below its target.
HEATING_TOLERANCE = 3.0


def is_heating(status: PrinterStatus) -> bool | None:
    """Return whether a heater is still warming up, or None if unknown."""
    pairs = (
        (status.nozzle_temp, status.nozzle_target),
        (status.bed_temp, status.bed_target),
    )
    known = [(t, g) for t, g in pairs if t is not None and g is not None]
    if not known:
        return None
    return any(g > 0 and t < g - HEATING_TOLERANCE for t, g in known)


# Fields the printer reports. ``state`` and ``remaining_seconds`` are derived.
CARRY_FIELDS: tuple[str, ...] = tuple(
    f.name for f in fields(PrinterStatus) if f.name not in ("state", "reported_state", "remaining_seconds")
)

# A field missing from a reply keeps its last known value for this many polls
# in a row. After that it is reported as unknown again, so a print that was
# cancelled does not look like it is still running.
MAX_CARRY_POLLS = 4
IDLE_NO_CARRY = frozenset({"elapsed_seconds", "file_name"})


def carry_forward(
    new: PrinterStatus, previous: PrinterStatus | None, missing: dict[str, int]
) -> set[str]:
    """Fill fields missing from ``new`` with the last known value.

    ``missing`` counts consecutive polls without a value per field and is
    updated in place. Returns the names of the fields that were carried over.
    """
    carried: set[str] = set()
    # An idle printer answers M27 with 0 and leaves M992/M994 empty. That is a
    # real answer, not a dropout, so the old file and elapsed time must not be
    # carried over (it would make a finished print look like a new one).
    idle_reply = new.progress == 0
    for name in CARRY_FIELDS:
        if idle_reply and name in IDLE_NO_CARRY:
            continue
        if getattr(new, name) is not None:
            missing[name] = 0
            continue
        last = getattr(previous, name) if previous is not None else None
        if last is not None and missing.get(name, 0) < MAX_CARRY_POLLS:
            setattr(new, name, last)
            missing[name] = missing.get(name, 0) + 1
            carried.add(name)
    return carried


# The remaining time is extrapolated from how long the last few percent took.
# The printer's progress is not linear in time (it was ~5x slower per percent
# at the start of a real print than at the end), so a long-run average is far
# off; the recent pace is a much better guide. One percent alone is too noisy
# because the printer reports whole percents and we poll every few seconds.
RATE_WINDOW_PERCENT = 3


class RemainingTimeEstimator:
    """Estimate the time left from the pace of the most recent progress."""

    def __init__(self, window_percent: int = RATE_WINDOW_PERCENT) -> None:
        """Initialize the estimator."""
        self._window = window_percent
        # (elapsed seconds, progress) at the moment each new percent was first seen
        self._samples: list[tuple[int, int]] = []

    def reset(self) -> None:
        """Forget the current print."""
        self._samples.clear()

    def update(self, progress: int | None, elapsed: int | None) -> int | None:
        """Record a reading and return the estimated seconds left, if known."""
        if progress is None or elapsed is None or elapsed <= 0:
            return None

        if self._samples and (
            elapsed < self._samples[-1][0] or progress < self._samples[-1][1]
        ):
            self.reset()  # a new print started

        if not self._samples or progress > self._samples[-1][1]:
            self._samples.append((elapsed, progress))

        end_elapsed, end_progress = self._samples[-1]
        if end_progress >= 100:
            return 0

        reference = next(
            (s for s in reversed(self._samples) if s[1] <= end_progress - self._window),
            None,
        )
        if reference is None:
            return None  # not enough movement yet

        seconds_per_percent = (end_elapsed - reference[0]) / (end_progress - reference[1])
        remaining = (100 - end_progress) * seconds_per_percent - (elapsed - end_elapsed)
        return max(0, round(remaining))


# Hard limits for heater targets. Enforced here, not only in the UI, so no
# caller can send a higher value.
TARGET_BED = "bed"
TARGET_NOZZLE = "nozzle"
MAX_TARGETS: dict[str, int] = {TARGET_BED: 100, TARGET_NOZZLE: 250}
_TARGET_COMMANDS: dict[str, str] = {TARGET_BED: "M140", TARGET_NOZZLE: "M104"}


# Print control. The printer's reported state lags a few seconds behind the
# command, so the new state is polled until it shows up.
COMMAND_PAUSE = "pause"
COMMAND_RESUME = "resume"
COMMAND_CANCEL = "cancel"
# command -> (gcode, states it may be sent in, state expected afterwards)
_PRINT_COMMANDS: dict[str, tuple[str, tuple[str, ...], str]] = {
    COMMAND_PAUSE: ("M25", (STATE_PRINTING,), STATE_PAUSED),
    COMMAND_RESUME: ("M24", (STATE_PAUSED,), STATE_PRINTING),
    # M26 stops the print for good; the printer also switches the heaters off.
    COMMAND_CANCEL: ("M26", (STATE_PRINTING, STATE_PAUSED), STATE_IDLE),
}
# Motion commands. The printer sends no position back, so the only check is that
# it was idle beforehand, answered and still reports idle afterwards.
COMMAND_HOME = "home"
COMMAND_MOTORS_OFF = "motors_off"
COMMAND_HOME_X = "home_x"
COMMAND_HOME_Y = "home_y"
COMMAND_HOME_Z = "home_z"
COMMAND_FAN_ON = "fan_on"
COMMAND_FAN_OFF = "fan_off"
# Only accepted while the printer is idle. Only G28 (all axes) was checked on a
# real printer; the rest are standard Marlin commands that were not tried yet.
_MOTION_COMMANDS: dict[str, str] = {
    COMMAND_HOME: "G28",
    COMMAND_MOTORS_OFF: "M84",
    COMMAND_HOME_X: "G28 X",
    COMMAND_HOME_Y: "G28 Y",
    COMMAND_HOME_Z: "G28 Z",
    COMMAND_FAN_ON: "M106 S255",
    COMMAND_FAN_OFF: "M107",
}

# Preheat presets: (nozzle, bed) in degrees. Always inside MAX_TARGETS.
PRESETS: dict[str, tuple[int, int]] = {
    "preheat_pla": (200, 60),
    "preheat_petg": (240, 70),
    "cool_down": (0, 0),
}
CONFIRM_TIMEOUT = 20.0
CONFIRM_INTERVAL = 2.0


# Manual G-code. A raw line bypasses the guarded buttons, so it is checked here.
MAX_GCODE_LENGTH = 100
_GCODE_CHARS = re.compile(r"[A-Za-z0-9 .\-+_:/,\"']+")
_GCODE_CODE = re.compile(r"^[GM]\d{1,4}$")
# Never sent: firmware update (M997), settings write/reset (M500, M502) and PID
# auto-tune (M303), which heats on its own.
BLOCKED_GCODES = frozenset({"M997", "M500", "M502", "M303"})
# Not accepted unless the printer reports idle: every G-code plus motor switches.
_MOTOR_CODES = frozenset({"M17", "M18", "M84"})
_HEATER_PARAMS: dict[str, tuple[str, str]] = {
    "M104": ("S", TARGET_NOZZLE),
    "M109": ("S", TARGET_NOZZLE),
    "M140": ("S", TARGET_BED),
    "M190": ("S", TARGET_BED),
}
_NOISE_LINE = re.compile(r"^(T0?:|WIFI:)")


def validate_gcode(line: str) -> tuple[str, str, bool]:
    """Check one manual G-code line.

    Returns ``(normalised line, code, needs_idle)`` or raises BluerCommandError.
    The heater limits and the fan range are enforced here, so a raw line cannot
    go beyond what the number entities allow.
    """
    if any(ch in line for ch in "\r\n\t\x00") or any(ord(ch) < 32 for ch in line):
        raise BluerCommandError("G-code must be a single line without control characters")
    text = " ".join(line.split()).upper()
    if not text:
        raise BluerCommandError("Empty G-code")
    if len(text) > MAX_GCODE_LENGTH:
        raise BluerCommandError(f"G-code is longer than {MAX_GCODE_LENGTH} characters")
    if not _GCODE_CHARS.fullmatch(text):
        raise BluerCommandError("G-code contains characters that are not allowed")
    tokens = text.split(" ")
    code = tokens[0]
    if not _GCODE_CODE.match(code):
        raise BluerCommandError(f"{code!r} is not a G or M code")
    if code in BLOCKED_GCODES:
        raise BluerCommandError(f"{code} is blocked")

    params: dict[str, float] = {}
    for token in tokens[1:]:
        if len(token) > 1 and token[0].isalpha():
            try:
                params[token[0]] = float(token[1:])
            except ValueError:
                continue
    if code in _HEATER_PARAMS:
        letter, heater = _HEATER_PARAMS[code]
        value = params.get(letter)
        if value is not None and not 0 <= value <= MAX_TARGETS[heater]:
            raise BluerCommandError(
                f"{heater} target {value:g} is outside 0-{MAX_TARGETS[heater]}"
            )
    if code == "M106":
        value = params.get("S")
        if value is not None and not 0 <= value <= 255:
            raise BluerCommandError("Fan speed must be 0-255")
    needs_idle = code.startswith("G") or code in _MOTOR_CODES
    return text, code, needs_idle


class BluerCommandError(Exception):
    """A command was refused or its effect could not be confirmed."""


class BluerClient:
    """Client for a Bluer v3 with an MKS WiFi module."""

    def __init__(
        self, host: str, port: int = DEFAULT_PORT, timeout: float = 5.0
    ) -> None:
        """Initialize the client."""
        self.host = host
        self.port = port
        self._timeout = timeout
        # The MKS module seems to serve one client at a time.
        self._lock = asyncio.Lock()

    async def async_get_status(self) -> PrinterStatus:
        """Connect, query the printer once and return the parsed status."""
        async with self._lock:
            return await self._get_status()

    async def _get_status(self) -> PrinterStatus:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self._timeout,
            )
        except (OSError, TimeoutError) as err:
            raise BluerConnectionError(
                f"Cannot connect to {self.host}:{self.port}: {err}"
            ) from err

        received: list[str] = []
        try:
            for command, token in QUERY_COMMANDS:
                received.append(await self._exchange(reader, writer, command, token))
        except OSError as err:
            raise BluerConnectionError(
                f"Connection to {self.host}:{self.port} failed: {err}"
            ) from err
        finally:
            writer.close()
            with suppress(OSError, TimeoutError):
                await writer.wait_closed()

        text = "".join(received)
        _LOGGER.debug("Raw printer reply: %r", text)
        status = parse_status(text)
        if status.is_empty:
            raise BluerConnectionError("Printer connected but sent no usable reply")
        return status

    async def async_set_target(self, kind: str, value: float) -> None:
        """Set the bed or nozzle target (0 switches the heater off).

        The target is sent as a whole number of degrees, then read back with
        M105 to confirm the printer took it.
        """
        if kind not in MAX_TARGETS:
            raise BluerCommandError(f"Unknown heater {kind!r}")
        target = round(value)
        if not 0 <= target <= MAX_TARGETS[kind]:
            raise BluerCommandError(
                f"{kind} target {target} is outside 0-{MAX_TARGETS[kind]}"
            )
        command = f"{_TARGET_COMMANDS[kind]} S{target}"

        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self._timeout,
                )
            except (OSError, TimeoutError) as err:
                raise BluerConnectionError(
                    f"Cannot connect to {self.host}:{self.port}: {err}"
                ) from err
            try:
                await self._exchange(reader, writer, command, "ok")
                await asyncio.sleep(1.0)
                reply = await self._exchange(reader, writer, "M105", "WIFI:")
            except OSError as err:
                raise BluerConnectionError(
                    f"Connection to {self.host}:{self.port} failed: {err}"
                ) from err
            finally:
                writer.close()
                with suppress(OSError, TimeoutError):
                    await writer.wait_closed()

        status = parse_status(reply)
        confirmed = (
            status.bed_target if kind == TARGET_BED else status.nozzle_target
        )
        if confirmed is None or round(confirmed) != target:
            raise BluerCommandError(
                f"Sent {command} but the printer reports target {confirmed}"
            )

    async def async_print_command(self, command: str) -> None:
        """Pause, resume or cancel the print and wait until the printer agrees.

        Refused unless the printer reports a state the command applies to
        (pause only while printing, resume only while paused, cancel while
        printing or paused), so nothing is sent to an idle printer.
        """
        if command not in _PRINT_COMMANDS:
            raise BluerCommandError(f"Unknown print command {command!r}")
        gcode, allowed_states, expected = _PRINT_COMMANDS[command]

        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self._timeout,
                )
            except (OSError, TimeoutError) as err:
                raise BluerConnectionError(
                    f"Cannot connect to {self.host}:{self.port}: {err}"
                ) from err
            try:
                current = await self._reported_state(reader, writer)
                if current not in allowed_states:
                    raise BluerCommandError(
                        f"Cannot {command}: printer state is {current or 'unknown'}, "
                        f"expected {' or '.join(allowed_states)}"
                    )
                await self._exchange(reader, writer, gcode, "ok")
                loop = asyncio.get_running_loop()
                deadline = loop.time() + CONFIRM_TIMEOUT
                while True:
                    await asyncio.sleep(CONFIRM_INTERVAL)
                    if await self._reported_state(reader, writer) == expected:
                        return
                    if loop.time() >= deadline:
                        break
            except OSError as err:
                raise BluerConnectionError(
                    f"Connection to {self.host}:{self.port} failed: {err}"
                ) from err
            finally:
                writer.close()
                with suppress(OSError, TimeoutError):
                    await writer.wait_closed()
        raise BluerCommandError(
            f"Sent {gcode} but the printer did not report {expected} in time"
        )

    async def async_motion_command(self, command: str) -> None:
        """Home all axes or release the motors. Only while the printer is idle."""
        if command not in _MOTION_COMMANDS:
            raise BluerCommandError(f"Unknown motion command {command!r}")
        gcode = _MOTION_COMMANDS[command]

        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self._timeout,
                )
            except (OSError, TimeoutError) as err:
                raise BluerConnectionError(
                    f"Cannot connect to {self.host}:{self.port}: {err}"
                ) from err
            try:
                current = await self._reported_state(reader, writer)
                if current != STATE_IDLE:
                    raise BluerCommandError(
                        f"Cannot {command}: printer state is {current or 'unknown'}, "
                        f"expected {STATE_IDLE}"
                    )
                await self._exchange(reader, writer, gcode, "ok")
                if await self._reported_state(reader, writer) != STATE_IDLE:
                    raise BluerCommandError(
                        f"Sent {gcode} but the printer no longer reports idle"
                    )
            except OSError as err:
                raise BluerConnectionError(
                    f"Connection to {self.host}:{self.port} failed: {err}"
                ) from err
            finally:
                writer.close()
                with suppress(OSError, TimeoutError):
                    await writer.wait_closed()

    async def async_apply_preset(self, preset: str) -> None:
        """Set both heater targets from a preset. Only while the printer is idle."""
        if preset not in PRESETS:
            raise BluerCommandError(f"Unknown preset {preset!r}")
        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self._timeout,
                )
            except (OSError, TimeoutError) as err:
                raise BluerConnectionError(
                    f"Cannot connect to {self.host}:{self.port}: {err}"
                ) from err
            try:
                current = await self._reported_state(reader, writer)
            except OSError as err:
                raise BluerConnectionError(
                    f"Connection to {self.host}:{self.port} failed: {err}"
                ) from err
            finally:
                writer.close()
                with suppress(OSError, TimeoutError):
                    await writer.wait_closed()
        if current != STATE_IDLE:
            raise BluerCommandError(
                f"Cannot apply {preset}: printer state is {current or 'unknown'}, "
                f"expected {STATE_IDLE}"
            )
        nozzle, bed = PRESETS[preset]
        # Nozzle first, each target read back by async_set_target.
        await self.async_set_target(TARGET_NOZZLE, nozzle)
        await self.async_set_target(TARGET_BED, bed)

    async def async_send_gcode(self, line: str) -> str:
        """Send one manual G-code line and return the printer's reply.

        The line is validated first (see ``validate_gcode``). Motion and motor
        commands are only sent while the printer reports idle. Temperature and
        Wi-Fi lines the module pushes on its own are left out of the reply.
        """
        text, code, needs_idle = validate_gcode(line)
        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=self._timeout,
                )
            except (OSError, TimeoutError) as err:
                raise BluerConnectionError(
                    f"Cannot connect to {self.host}:{self.port}: {err}"
                ) from err
            try:
                if needs_idle:
                    current = await self._reported_state(reader, writer)
                    if current != STATE_IDLE:
                        raise BluerCommandError(
                            f"Cannot send {code}: printer state is "
                            f"{current or 'unknown'}, expected {STATE_IDLE}"
                        )
                reply = await self._exchange(reader, writer, text, "ok", cap=5.0)
            except OSError as err:
                raise BluerConnectionError(
                    f"Connection to {self.host}:{self.port} failed: {err}"
                ) from err
            finally:
                writer.close()
                with suppress(OSError, TimeoutError):
                    await writer.wait_closed()
        lines = [
            ln.strip() for ln in reply.splitlines() if ln.strip() and not _NOISE_LINE.match(ln.strip())
        ]
        return "\n".join(lines)

    async def _reported_state(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> str | None:
        """Ask the printer for its own state (M997)."""
        reply = await self._exchange(reader, writer, "M997", "M997")
        return parse_status(reply).reported_state

    async def _exchange(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        command: str,
        token: str,
        quiet: float = 1.0,
        cap: float = 3.0,
    ) -> str:
        """Send one command and read until its reply token shows up.

        Stops early when the token has been seen, when nothing arrives for
        ``quiet`` seconds, or after ``cap`` seconds in total.
        """
        writer.write(f"{command}\r\n".encode())
        await writer.drain()

        loop = asyncio.get_running_loop()
        deadline = loop.time() + cap
        buffer = ""
        while token not in buffer:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                data = await asyncio.wait_for(
                    reader.read(4096), timeout=min(quiet, remaining)
                )
            except TimeoutError:
                break
            if not data:
                raise BluerConnectionError("Connection closed by the printer")
            buffer += data.decode(errors="replace")
        return buffer
