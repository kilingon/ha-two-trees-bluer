"""Tests for the Bluer client, using replies captured from a real printer."""

import asyncio
import importlib.util
import pathlib
import sys

import pytest

_PATH = (
    pathlib.Path(__file__).parents[1]
    / "custom_components"
    / "two_trees_bluer"
    / "client.py"
)
_spec = importlib.util.spec_from_file_location("bluer_client", _PATH)
client_mod = importlib.util.module_from_spec(_spec)
sys.modules["bluer_client"] = client_mod
_spec.loader.exec_module(client_mod)

# Real replies from a Bluer v3 (192.168.2.32:8080) in the middle of a print.
REPLIES = {
    "M115": (
        "ok\r\nFIRMWARE_NAME:TFT28/32\r\n"
        "T:239 /240 B:99 /100 T0:239 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-58\r\n"
    ),
    "M105": (
        "ok\nT:240 /240 B:97 /100 T0:240 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-57\r\n"
    ),
    "M27": (
        "ok\r\nM27 7\r\n"
        "T:240 /240 B:99 /100 T0:240 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-57\r\n"
    ),
    "M992": "ok\r\nM992 00:40:49\r\n",
    "M994": (
        "ok\r\nM994 1:/TWOTB_Exquisite_Blad-Bojo.gcode;-788190462\r\n"
        "T:240 /240 B:100 /100 T0:240 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-54\r\n"
    ),
}


def test_parse_captured_replies():
    status = client_mod.parse_status("".join(REPLIES.values()))
    assert status.firmware == "TFT28/32"
    assert status.nozzle_temp == 240.0
    assert status.nozzle_target == 240.0
    assert status.bed_temp == 100.0
    assert status.bed_target == 100.0
    assert status.wifi_rssi == -54
    assert status.progress == 7
    assert status.elapsed_seconds == 40 * 60 + 49
    assert status.file_name == "TWOTB_Exquisite_Blad-Bojo.gcode"
    assert not status.is_empty


def test_parse_ignores_noise():
    status = client_mod.parse_status("ok\r\n\r\ngarbage line\r\n")
    assert status.is_empty


def test_parse_empty_file_name():
    status = client_mod.parse_status("M994 ;0\r\n")
    assert status.file_name is None


def _status(**kwargs):
    base = {
        "progress": 7,
        "elapsed_seconds": 100,
        "file_name": "a.gcode",
    }
    base.update(kwargs)
    return client_mod.PrinterStatus(**base)


def test_state_printing():
    assert client_mod.derive_state(_status(), None) == "printing"
    assert client_mod.derive_state(_status(), 90) == "printing"


def test_state_paused_when_timer_stalls():
    assert client_mod.derive_state(_status(), 100) == "paused"


@pytest.mark.parametrize(
    "overrides",
    [
        {"progress": None},
        {"progress": 100},
        {"elapsed_seconds": 0},
        {"elapsed_seconds": None},
        {"file_name": None},
    ],
)
def test_state_idle(overrides):
    assert client_mod.derive_state(_status(**overrides), 50) == "idle"


async def _handle(reader, writer):
    while True:
        line = await reader.readline()
        if not line:
            break
        command = line.decode().strip()
        writer.write(REPLIES.get(command, "ok\r\n").encode())
        await writer.drain()
    writer.close()


def test_client_against_fake_printer():
    async def run():
        server = await asyncio.start_server(_handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            client = client_mod.BluerClient("127.0.0.1", port, timeout=2)
            return await client.async_get_status()

    status = asyncio.run(run())
    assert status.firmware == "TFT28/32"
    assert status.nozzle_temp == 240.0
    assert status.bed_target == 100.0
    assert status.progress == 7
    assert status.elapsed_seconds == 2449
    assert status.file_name == "TWOTB_Exquisite_Blad-Bojo.gcode"


def test_client_connection_refused():
    client = client_mod.BluerClient("127.0.0.1", 1, timeout=1)
    with pytest.raises(client_mod.BluerConnectionError):
        asyncio.run(client.async_get_status())


# --- carry_forward ----------------------------------------------------------


def test_carry_forward_keeps_last_value_for_a_while():
    previous = client_mod.PrinterStatus(progress=40, elapsed_seconds=900, file_name="a.gcode")
    missing: dict[str, int] = {}
    last = previous
    for poll in range(client_mod.MAX_CARRY_POLLS):
        new = client_mod.PrinterStatus(nozzle_temp=240.0)
        carried = client_mod.carry_forward(new, last, missing)
        assert {"progress", "elapsed_seconds", "file_name"} <= carried, poll
        assert new.progress == 40
        last = new
    # One more empty poll in a row: the value finally expires.
    new = client_mod.PrinterStatus(nozzle_temp=240.0)
    client_mod.carry_forward(new, last, missing)
    assert new.progress is None
    assert new.file_name is None


def test_carry_forward_counter_resets_when_value_returns():
    missing: dict[str, int] = {}
    last = client_mod.PrinterStatus(progress=40)
    new = client_mod.PrinterStatus()
    client_mod.carry_forward(new, last, missing)
    assert missing["progress"] == 1
    fresh = client_mod.PrinterStatus(progress=41)
    assert "progress" not in client_mod.carry_forward(fresh, new, missing)
    assert missing["progress"] == 0


def test_carry_forward_without_previous_status():
    new = client_mod.PrinterStatus(progress=5)
    assert client_mod.carry_forward(new, None, {}) == set()


# --- RemainingTimeEstimator -------------------------------------------------


def test_estimator_needs_some_movement_first():
    est = client_mod.RemainingTimeEstimator(window_percent=3)
    assert est.update(10, 600) is None
    assert est.update(11, 660) is None
    assert est.update(12, 720) is None
    assert est.update(13, 780) is not None


def test_estimator_uses_recent_pace_and_time_into_current_step():
    est = client_mod.RemainingTimeEstimator(window_percent=3)
    for percent, elapsed in ((10, 600), (11, 660), (12, 720), (13, 780)):
        remaining = est.update(percent, elapsed)
    assert remaining == 87 * 60  # 60 s per percent, 87 percent to go
    # 30 s later, still at 13 percent: that time already counts.
    assert est.update(13, 810) == 87 * 60 - 30


def test_estimator_pace_follows_speed_changes():
    est = client_mod.RemainingTimeEstimator(window_percent=3)
    # slow start: 240 s per percent
    for percent in range(10, 14):
        est.update(percent, 600 + (percent - 10) * 240)
    slow = est.update(13, 600 + 3 * 240)
    # then 30 s per percent
    elapsed = 600 + 3 * 240
    for percent in range(14, 20):
        elapsed += 30
        fast = est.update(percent, elapsed)
    assert fast < slow


def test_estimator_resets_for_a_new_print():
    est = client_mod.RemainingTimeEstimator(window_percent=3)
    for percent, elapsed in ((50, 3000), (51, 3060), (52, 3120), (53, 3180)):
        est.update(percent, elapsed)
    assert est.update(2, 120) is None  # elapsed went backwards
    assert est.update(3, 180) is None


def test_estimator_ignores_missing_input():
    est = client_mod.RemainingTimeEstimator()
    assert est.update(None, 100) is None
    assert est.update(10, None) is None
    assert est.update(10, 0) is None


def test_estimator_reports_zero_at_100_percent():
    est = client_mod.RemainingTimeEstimator(window_percent=3)
    for percent, elapsed in ((96, 900), (97, 930), (98, 960), (99, 990), (100, 1020)):
        remaining = est.update(percent, elapsed)
    assert remaining == 0


def _replay(window):
    import json

    data = json.loads(
        (pathlib.Path(__file__).parent / "fixtures" / "real_print.json").read_text()
    )
    est = client_mod.RemainingTimeEstimator(window)
    for elapsed, progress in data["samples"]:
        yield progress, data["total_seconds"] - elapsed, est.update(progress, elapsed)


def test_estimator_against_a_real_print():
    """Replay a recorded 2 h 25 min print (poll every 15 s).

    The printer's progress is far from linear in time (it ran ~5x slower per
    percent early on), and this is what the estimator really does on it:

    * below ~40 %: unreliable, anywhere from -43 % to +345 % of the true value
    * 40 % to 74 %: always a bit too short, between -35 % and +5 %
    * above ~80 %: too short by several minutes (the last percents are slow)

    Only the middle band is asserted; the other two are documented limits.
    """
    checked = 0
    for progress, actual, estimate in _replay(3):
        if 40 <= progress <= 74:
            assert estimate is not None
            error = (estimate - actual) / actual
            assert -0.35 <= error <= 0.05, (progress, actual, estimate)
            checked += 1
    assert checked > 60
    # Never negative, and exactly zero when the print is done.
    estimates = [e for _, _, e in _replay(3) if e is not None]
    assert min(estimates) == 0


# --- detect_event / is_heating ---------------------------------------------


def _with_state(state, progress=50):
    return client_mod.PrinterStatus(state=state, progress=progress)


@pytest.mark.parametrize(
    ("previous", "state", "progress", "expected"),
    [
        ("idle", "printing", 1, "started"),
        ("printing", "paused", 30, "paused"),
        ("paused", "printing", 30, "resumed"),
        ("printing", "idle", 100, "finished"),
        ("paused", "idle", 100, "finished"),
        ("printing", "idle", 40, "stopped"),
        ("paused", "idle", 40, "stopped"),
        ("printing", "idle", None, "stopped"),
        # no change, or a transition we cannot interpret
        ("printing", "printing", 30, None),
        ("idle", "idle", 0, None),
        ("idle", "paused", 30, None),
        # previous state unknown (first poll, or after a long outage)
        (None, "printing", 30, None),
        (None, "idle", 100, None),
    ],
)
def test_detect_event(previous, state, progress, expected):
    status = _with_state(state, progress)
    assert client_mod.detect_event(previous, status) == expected


def test_detect_event_without_state():
    assert client_mod.detect_event("printing", client_mod.PrinterStatus()) is None


def test_is_heating():
    heat = client_mod.is_heating
    P = client_mod.PrinterStatus
    assert heat(P(nozzle_temp=100, nozzle_target=240, bed_temp=60, bed_target=60)) is True
    assert heat(P(nozzle_temp=240, nozzle_target=240, bed_temp=60, bed_target=60)) is False
    # within tolerance of the target (real print: 239 / 240)
    assert heat(P(nozzle_temp=239, nozzle_target=240, bed_temp=99, bed_target=100)) is False
    # cooling down or off: target 0 is never "heating"
    assert heat(P(nozzle_temp=180, nozzle_target=0, bed_temp=50, bed_target=0)) is False
    # only the bed is reported
    assert heat(P(bed_temp=30, bed_target=60)) is True
    assert heat(P()) is None


IDLE_REPLY = "ok\r\nM27 0\r\n"  # real reply captured from an idle printer


def test_idle_reply_is_idle():
    status = client_mod.parse_status(IDLE_REPLY)
    assert (status.progress, status.elapsed_seconds, status.file_name) == (0, None, None)
    assert client_mod.derive_state(status, None) == "idle"


def test_idle_after_finished_print_does_not_look_like_printing():
    previous = client_mod.PrinterStatus(progress=100, elapsed_seconds=8721, file_name="X.gcode")
    missing: dict[str, int] = {}
    for _ in range(6):
        status = client_mod.parse_status(IDLE_REPLY)
        carried = client_mod.carry_forward(status, previous, missing)
        assert not carried
        assert client_mod.derive_state(status, previous.elapsed_seconds) == "idle"
        previous = status


# --- heater target commands -------------------------------------------------


class _StatefulPrinter:
    """Fake MKS module that records commands and keeps heater targets."""

    def __init__(self, ignore_heaters=False):
        self.commands = []
        self.bed = 0
        self.nozzle = 0
        self.ignore = ignore_heaters

    async def handle(self, reader, writer):
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.decode().strip()
            self.commands.append(cmd)
            if cmd.startswith("M140 S") and not self.ignore:
                self.bed = int(cmd[6:])
            if cmd.startswith("M104 S") and not self.ignore:
                self.nozzle = int(cmd[6:])
            if cmd == "M105":
                writer.write(
                    f"ok\nT:25 /{self.nozzle} B:24 /{self.bed} T0:25 /0\r\nWIFI:-57\r\n".encode()
                )
            else:
                writer.write(b"ok\r\n")
            await writer.drain()
        writer.close()


async def _serve(printer):
    server = await asyncio.start_server(printer.handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def test_set_bed_and_nozzle_target():
    printer = _StatefulPrinter()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    await client.async_set_target("bed", 60)
    await client.async_set_target("nozzle", 200.4)
    server.close()
    assert (printer.bed, printer.nozzle) == (60, 200)
    assert "M140 S60" in printer.commands and "M104 S200" in printer.commands


@pytest.mark.parametrize(
    ("kind", "value"),
    [("bed", 101), ("nozzle", 251), ("bed", -1), ("nozzle", 1000), ("fan", 10)],
)
async def test_target_limits_are_enforced_in_client(kind, value):
    printer = _StatefulPrinter()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_set_target(kind, value)
    server.close()
    assert printer.commands == []  # nothing was sent


async def test_unconfirmed_target_raises():
    printer = _StatefulPrinter(ignore_heaters=True)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_set_target("bed", 40)
    server.close()


# --- M997 reported state ----------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("WIFI:-57\r\nok\r\nM997 IDLE\r\nT:33 /0 B:26 /0\r\n", "idle"),  # real reply
        ("ok\r\nM997 PRINTING\r\n", "printing"),
        ("ok\r\nM997 PAUSE\r\n", "paused"),
        ("ok\r\nM997 NOT CONNECTED\r\n", None),
        ("ok\r\n", None),
    ],
)
def test_parse_reported_state(reply, expected):
    assert client_mod.parse_status(reply).reported_state == expected


def test_reported_state_wins_over_heuristic():
    # Looks like a running print to the heuristic, but the printer says PAUSE.
    status = client_mod.PrinterStatus(
        progress=40, elapsed_seconds=500, file_name="X.gcode", reported_state="paused"
    )
    assert client_mod.derive_state(status, None) == "paused"
    status.reported_state = "idle"
    assert client_mod.derive_state(status, None) == "idle"


def test_reported_state_is_never_carried_forward():
    previous = client_mod.PrinterStatus(reported_state="printing", progress=5)
    new = client_mod.PrinterStatus(progress=6)
    client_mod.carry_forward(new, previous, {})
    assert new.reported_state is None


def test_finished_when_progress_was_reset_before_we_polled():
    # M27 already back to 0 at the first idle poll, but the print was at 99+ %.
    idle = client_mod.PrinterStatus(progress=0, reported_state="idle", state="idle")
    assert client_mod.detect_event("printing", idle, last_progress=100) == "finished"
    assert client_mod.detect_event("printing", idle, last_progress=99) == "finished"
    assert client_mod.detect_event("printing", idle, last_progress=60) == "stopped"
    assert client_mod.detect_event("printing", idle, last_progress=None) == "stopped"


# --- pause / resume ---------------------------------------------------------


class _PrintingPrinter:
    """Fake printer whose reported state lags behind M25 / M24 like the real one."""

    def __init__(self, state="PRINTING", lag=2, obey=True):
        self.state = state
        self.lag = lag  # M997 replies that still show the old state
        self.obey = obey
        self.pending = None
        self.commands = []

    async def handle(self, reader, writer):
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.decode().strip()
            self.commands.append(cmd)
            if cmd in ("M25", "M24") and self.obey:
                self.pending = ("PAUSE" if cmd == "M25" else "PRINTING", self.lag)
            if cmd == "M997":
                if self.pending:
                    new, left = self.pending
                    if left <= 0:
                        self.state, self.pending = new, None
                    else:
                        self.pending = (new, left - 1)
                writer.write(f"ok\r\nM997 {self.state}\r\n".encode())
            else:
                writer.write(b"ok\r\n")
            await writer.drain()
        writer.close()


@pytest.fixture
def fast_confirm(monkeypatch):
    monkeypatch.setattr(client_mod, "CONFIRM_INTERVAL", 0.01)
    monkeypatch.setattr(client_mod, "CONFIRM_TIMEOUT", 0.5)


async def test_pause_then_resume_waits_for_lagging_state(fast_confirm):
    printer = _PrintingPrinter()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    await client.async_print_command("pause")
    assert printer.state == "PAUSE"
    await client.async_print_command("resume")
    assert printer.state == "PRINTING"
    server.close()
    assert [c for c in printer.commands if c in ("M25", "M24")] == ["M25", "M24"]


@pytest.mark.parametrize(
    ("state", "command"), [("IDLE", "pause"), ("IDLE", "resume"), ("PRINTING", "resume"), ("PAUSE", "pause")]
)
async def test_print_command_refused_in_wrong_state(fast_confirm, state, command):
    printer = _PrintingPrinter(state=state)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_print_command(command)
    server.close()
    assert "M25" not in printer.commands and "M24" not in printer.commands


async def test_unconfirmed_pause_raises(fast_confirm):
    printer = _PrintingPrinter(obey=False)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_print_command("pause")
    server.close()


async def test_unknown_print_command_sends_nothing():
    printer = _PrintingPrinter()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_print_command("format")
    server.close()
    assert printer.commands == []


@pytest.mark.parametrize("state", ["PRINTING", "PAUSE"])
async def test_cancel_works_while_printing_or_paused(fast_confirm, state):
    printer = _PrintingPrinter(state=state)
    printer_cancel_to_idle(printer)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    await client.async_print_command("cancel")
    server.close()
    assert printer.state == "IDLE"
    assert "M26" in printer.commands


async def test_cancel_refused_when_idle(fast_confirm):
    printer = _PrintingPrinter(state="IDLE")
    printer_cancel_to_idle(printer)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_print_command("cancel")
    server.close()
    assert "M26" not in printer.commands


def printer_cancel_to_idle(printer):
    """Teach the fake printer that M26 stops the print."""
    original = printer.handle

    async def handle(reader, writer):
        class _Spy:
            def __init__(self, inner):
                self._inner = inner

            async def readline(self):
                line = await self._inner.readline()
                if line.decode().strip() == "M26":
                    printer.pending = ("IDLE", printer.lag)
                return line

        await original(_Spy(reader), writer)

    printer.handle = handle


# --- motion (home / motors off) ---------------------------------------------


@pytest.mark.parametrize(("command", "gcode"), [("home", "G28"), ("motors_off", "M84")])
async def test_motion_command_sent_when_idle(command, gcode):
    printer = _PrintingPrinter(state="IDLE")
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    await client.async_motion_command(command)
    server.close()
    assert gcode in printer.commands


@pytest.mark.parametrize("state", ["PRINTING", "PAUSE"])
@pytest.mark.parametrize("command", ["home", "motors_off"])
async def test_motion_command_refused_unless_idle(state, command):
    printer = _PrintingPrinter(state=state)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_motion_command(command)
    server.close()
    assert "G28" not in printer.commands and "M84" not in printer.commands


async def test_unknown_motion_command_sends_nothing():
    printer = _PrintingPrinter(state="IDLE")
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_motion_command("G0 Z-50")
    server.close()
    assert printer.commands == []


@pytest.mark.parametrize(
    ("command", "gcode"),
    [("home_x", "G28 X"), ("home_y", "G28 Y"), ("home_z", "G28 Z"),
     ("fan_on", "M106 S255"), ("fan_off", "M107")],
)
async def test_axis_and_fan_commands_when_idle(command, gcode):
    printer = _PrintingPrinter(state="IDLE")
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    await client.async_motion_command(command)
    server.close()
    assert gcode in printer.commands


@pytest.mark.parametrize("command", ["home_x", "home_y", "home_z", "fan_on", "fan_off"])
async def test_axis_and_fan_refused_while_printing(command):
    printer = _PrintingPrinter(state="PRINTING")
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_motion_command(command)
    server.close()
    assert printer.commands == ["M997"]


def test_presets_are_inside_the_limits():
    for nozzle, bed in client_mod.PRESETS.values():
        assert 0 <= nozzle <= client_mod.MAX_TARGETS["nozzle"]
        assert 0 <= bed <= client_mod.MAX_TARGETS["bed"]


@pytest.mark.parametrize("state", ["PRINTING", "PAUSE"])
async def test_preset_refused_unless_idle(state):
    printer = _PrintingPrinter(state=state)
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_apply_preset("preheat_pla")
    server.close()
    assert not any(c.startswith(("M104", "M140")) for c in printer.commands)


async def test_preset_sets_both_targets_when_idle():
    printer = _StatefulIdle()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    await client.async_apply_preset("preheat_pla")
    server.close()
    assert (printer.nozzle, printer.bed) == (200, 60)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_apply_preset("preheat_abs")


class _StatefulIdle(_StatefulPrinter):
    """Idle printer that answers M997 and keeps heater targets."""

    async def handle(self, reader, writer):
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.decode().strip()
            self.commands.append(cmd)
            if cmd.startswith("M140 S"):
                self.bed = int(cmd[6:])
            if cmd.startswith("M104 S"):
                self.nozzle = int(cmd[6:])
            if cmd == "M105":
                writer.write(
                    f"ok\nT:25 /{self.nozzle} B:24 /{self.bed} T0:25 /0\r\nWIFI:-57\r\n".encode()
                )
            elif cmd == "M997":
                writer.write(b"ok\r\nM997 IDLE\r\n")
            else:
                writer.write(b"ok\r\n")
            await writer.drain()
        writer.close()


# --- manual G-code ----------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "code", "needs_idle"),
    [
        ("m105", "M105", False),
        ("  M106   S128 ", "M106", False),
        ("M104 S200", "M104", False),
        ("M140 S100", "M140", False),
        ("G28 X", "G28", True),
        ("G1 X10 F3000", "G1", True),
        ("M84", "M84", True),
        ('M117 "hello"', "M117", False),
    ],
)
def test_validate_gcode_accepts(line, code, needs_idle):
    text, got_code, got_idle = client_mod.validate_gcode(line)
    assert (got_code, got_idle) == (code, needs_idle)
    assert text == " ".join(line.upper().split())


@pytest.mark.parametrize(
    "line",
    [
        "", "   ", "HELLO", "G", "X10", "M997", "m997", "M500", "M502", "M303 S200",
        "M104 S251", "M104 S-5", "M109 S300", "M140 S101", "M190 S500", "M106 S256",
        "M105; M997", "M105\nM997", "M105\r\nG28", "M105 *12", "G" + "1" * 200,
        "G28 $(reboot)", "M105|M997",
    ],
)
def test_validate_gcode_rejects(line):
    with pytest.raises(client_mod.BluerCommandError):
        client_mod.validate_gcode(line)


async def test_send_gcode_returns_reply_without_noise():
    printer = _StatefulIdle()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    reply = await client.async_send_gcode("m105")
    server.close()
    assert "M105" in printer.commands
    assert "WIFI" not in reply and "T:" not in reply


async def test_send_motion_gcode_needs_idle_but_other_codes_do_not():
    printer = _PrintingPrinter(state="PRINTING")
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    with pytest.raises(client_mod.BluerCommandError):
        await client.async_send_gcode("G28")
    assert "G28" not in printer.commands
    await client.async_send_gcode("M220 S100")  # not motion: allowed while printing
    server.close()
    assert "M220 S100" in printer.commands


async def test_blocked_gcode_sends_nothing():
    printer = _StatefulIdle()
    server, port = await _serve(printer)
    client = client_mod.BluerClient("127.0.0.1", port)
    for line in ("M997", "M104 S999", "G28; M997"):
        with pytest.raises(client_mod.BluerCommandError):
            await client.async_send_gcode(line)
    server.close()
    assert printer.commands == []
