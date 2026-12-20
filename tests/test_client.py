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
