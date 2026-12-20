"""Async client for the MKS WiFi TCP protocol used by the Two Trees Bluer v3.

The printer's WiFi module listens on a raw TCP socket (port 8080). Each line
sent is one G-code command terminated by CRLF; the printer answers with ``ok``
plus a reply line and also pushes temperature lines on its own.

This module has no Home Assistant imports so it can be tested standalone.

Only read-only queries are ever sent. Do not add motion, heating or any other
state-changing command to ``QUERY_COMMANDS``.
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
    state: str | None = None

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

        if (match := _FILE_RE.match(line)) is not None:
            # "M994 1:/NAME.gcode;<size>" - the size field is unreliable.
            path = match.group(1).rsplit(";", 1)[0]
            name = re.split(r"[/:]", path)[-1].strip()
            status.file_name = name or None

    return status


def derive_state(status: PrinterStatus, previous_elapsed: int | None) -> str:
    """Infer idle / printing / paused.

    The protocol replies we have verified do not include an explicit state, so
    this is a heuristic: a print is running when a file is loaded, progress is
    below 100 % and the elapsed timer is non-zero. If the elapsed timer did not
    advance since the previous poll, the print is treated as paused.
    """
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


class BluerClient:
    """Read-only client for a Bluer v3 with an MKS WiFi module."""

    def __init__(
        self, host: str, port: int = DEFAULT_PORT, timeout: float = 5.0
    ) -> None:
        """Initialize the client."""
        self.host = host
        self.port = port
        self._timeout = timeout

    async def async_get_status(self) -> PrinterStatus:
        """Connect, query the printer once and return the parsed status."""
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
