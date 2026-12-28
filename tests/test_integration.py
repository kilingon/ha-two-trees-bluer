"""End-to-end tests inside a real Home Assistant core with a fake printer."""

import asyncio

import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.two_trees_bluer.const import DOMAIN

REPLIES = {
    "M115": (
        "ok\r\nFIRMWARE_NAME:TFT28/32\r\n"
        "T:239 /240 B:99 /100 T0:239 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-58\r\n"
    ),
    "M105": "ok\nT:240 /240 B:97 /100 T0:240 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-57\r\n",
    "M27": "ok\r\nM27 7\r\nT:240 /240 B:99 /100 T0:240 /240 T1:0 /0 @:0 B@:0\r\n",
    "M992": "ok\r\nM992 00:40:49\r\n",
    "M994": (
        "ok\r\nM994 1:/TWOTB_Exquisite_Blad-Bojo.gcode;-788190462\r\n"
        "T:240 /240 B:100 /100 T0:240 /240 T1:0 /0 @:0 B@:0\r\nWIFI:-54\r\n"
    ),
}


async def _handle(reader, writer):
    while True:
        line = await reader.readline()
        if not line:
            break
        writer.write(REPLIES.get(line.decode().strip(), "ok\r\n").encode())
        await writer.drain()
    writer.close()


@pytest.fixture
async def fake_printer():
    """Run a fake MKS WiFi printer on a random local port."""
    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    yield port
    server.close()
    await server.wait_closed()


async def test_config_flow_creates_entry(hass: HomeAssistant, fake_printer) -> None:
    """The user can add the printer through the UI."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "127.0.0.1", CONF_PORT: fake_printer},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: "127.0.0.1", CONF_PORT: fake_printer}


async def test_config_flow_cannot_connect(hass: HomeAssistant) -> None:
    """An unreachable printer shows an error and stays on the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: 1}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_config_flow_duplicate_aborts(hass: HomeAssistant, fake_printer) -> None:
    """The same host and port cannot be added twice."""
    MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"127.0.0.1:{fake_printer}",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: fake_printer},
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: fake_printer}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_sensors_report_printer_values(hass: HomeAssistant, fake_printer) -> None:
    """After setup the sensors carry the values the printer reported."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"127.0.0.1:{fake_printer}",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: fake_printer},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)

    def state_of(key: str) -> str:
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{key}"
        )
        assert entity_id is not None, key
        state = hass.states.get(entity_id)
        assert state is not None, key
        return state.state

    assert float(state_of("nozzle_temperature")) == 240.0
    assert float(state_of("bed_target")) == 100.0
    assert state_of("progress") == "7"
    assert state_of("state") == "printing"
    assert state_of("file_name") == "TWOTB_Exquisite_Blad-Bojo.gcode"
    # Elapsed is stored in seconds and displayed in minutes (2449 s = 40.8 min).
    assert round(float(state_of("elapsed"))) == 41

    assert await hass.config_entries.async_unload(entry.entry_id)


# --- last known value, retry and remaining time -----------------------------

from unittest.mock import AsyncMock, patch  # noqa: E402

from custom_components.two_trees_bluer import coordinator as coordinator_mod  # noqa: E402
from custom_components.two_trees_bluer.client import (  # noqa: E402
    BluerConnectionError,
    PrinterStatus,
)

GET_STATUS = "custom_components.two_trees_bluer.client.BluerClient.async_get_status"


async def _setup(hass: HomeAssistant, port: int, monkeypatch):
    monkeypatch.setattr(coordinator_mod, "RETRY_DELAY", 0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"127.0.0.1:{port}",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: port},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)

    def state_of(key: str) -> str:
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{key}"
        )
        assert entity_id is not None, key
        return hass.states.get(entity_id).state

    return entry, entry.runtime_data, state_of


def _status(progress, elapsed, **extra):
    return PrinterStatus(
        progress=progress,
        elapsed_seconds=elapsed,
        file_name="a.gcode",
        nozzle_temp=240.0,
        **extra,
    )


async def test_dropouts_keep_last_value_then_become_unavailable(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """A few failed polls in a row keep the last data; a long outage does not."""
    from custom_components.two_trees_bluer.const import MAX_STALE_POLLS

    _, coordinator, state_of = await _setup(hass, fake_printer, monkeypatch)
    assert state_of("state") == "printing"
    assert state_of("progress") == "7"

    failing = AsyncMock(side_effect=BluerConnectionError("dropped"))
    with patch(GET_STATUS, failing):
        for _ in range(MAX_STALE_POLLS):
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            assert state_of("state") == "printing"
            assert state_of("progress") == "7"
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state_of("state") == "unavailable"
        assert state_of("progress") == "unavailable"

    # The printer comes back.
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state_of("state") == "printing"


async def test_single_failed_attempt_is_retried(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """One bad attempt followed by a good one never shows up in Home Assistant."""
    _, coordinator, state_of = await _setup(hass, fake_printer, monkeypatch)
    flaky = AsyncMock(
        side_effect=[BluerConnectionError("blip"), _status(9, 2600)]
    )
    with patch(GET_STATUS, flaky):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert flaky.await_count == 2
    assert state_of("progress") == "9"
    assert state_of("state") == "printing"


async def test_partial_reply_does_not_flip_to_idle(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """A reply without progress, time and file keeps the last values."""
    _, coordinator, state_of = await _setup(hass, fake_printer, monkeypatch)
    partial = AsyncMock(return_value=PrinterStatus(nozzle_temp=239.0))
    with patch(GET_STATUS, partial):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert state_of("state") == "printing"
    assert state_of("progress") == "7"
    assert state_of("file_name") == "TWOTB_Exquisite_Blad-Bojo.gcode"
    assert float(state_of("nozzle_temperature")) == 239.0


async def test_remaining_time_sensor(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """The sensor is unknown at first, then follows the recent pace."""
    _, coordinator, state_of = await _setup(hass, fake_printer, monkeypatch)
    assert state_of("remaining_time") == "unknown"  # no movement yet

    # 60 s per percent from 8 % on.
    readings = [_status(p, 2449 + (p - 7) * 60) for p in (8, 9, 10, 11)]
    with patch(GET_STATUS, AsyncMock(side_effect=readings)):
        for _ in readings:
            await coordinator.async_refresh()
            await hass.async_block_till_done()
    assert coordinator.data.remaining_seconds == 89 * 60
    assert float(state_of("remaining_time")) == 89.0  # minutes


async def test_remaining_time_is_unknown_when_idle(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """With no print loaded there is nothing to estimate."""
    _, coordinator, state_of = await _setup(hass, fake_printer, monkeypatch)
    idle = AsyncMock(return_value=PrinterStatus(nozzle_temp=25.0, progress=0, elapsed_seconds=0))
    with patch(GET_STATUS, idle):
        # progress/elapsed carried from the print for a few polls, so exhaust them
        for _ in range(6):
            await coordinator.async_refresh()
            await hass.async_block_till_done()
    assert state_of("state") == "idle"
    assert state_of("remaining_time") == "unknown"


# --- events and binary sensors ----------------------------------------------


def _entity_id(hass, entry, platform, key):
    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )


async def _refresh(hass, coordinator, *statuses):
    with patch(GET_STATUS, AsyncMock(side_effect=list(statuses))):
        for _ in statuses:
            await coordinator.async_refresh()
            await hass.async_block_till_done()


async def test_print_events_fire_once_per_transition(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """Pause, resume, finish and start each fire exactly one event."""
    entry, coordinator, _ = await _setup(hass, fake_printer, monkeypatch)
    event_id = _entity_id(hass, entry, "event", "print_event")
    assert event_id is not None

    # Nothing fires for the print that was already running at startup.
    assert hass.states.get(event_id).state == "unknown"

    def last():
        return hass.states.get(event_id).attributes.get("event_type")

    # elapsed 2449 -> same value again means the timer stalled: paused
    await _refresh(hass, coordinator, _status(8, 2449))
    assert last() == "paused"
    paused_at = hass.states.get(event_id).state

    # An unchanged poll (also a stale one) must not fire it again.
    await _refresh(hass, coordinator, _status(8, 2449))
    assert hass.states.get(event_id).state == paused_at

    await _refresh(hass, coordinator, _status(9, 2509))
    assert last() == "resumed"

    await _refresh(hass, coordinator, _status(100, 8721))
    assert last() == "finished"
    assert hass.states.get(event_id).attributes["file_name"] == "a.gcode"
    assert hass.states.get(event_id).attributes["progress"] == 100

    await _refresh(hass, coordinator, _status(1, 30))
    assert last() == "started"


async def test_cancelled_print_fires_stopped(
    hass: HomeAssistant, fake_printer, monkeypatch
) -> None:
    """Going idle before 100 % is reported as stopped."""
    entry, coordinator, _ = await _setup(hass, fake_printer, monkeypatch)
    event_id = _entity_id(hass, entry, "event", "print_event")
    idle = PrinterStatus(nozzle_temp=25.0, progress=0, elapsed_seconds=0)
    await _refresh(hass, coordinator, idle)
    assert hass.states.get(event_id).attributes["event_type"] == "stopped"


async def test_binary_sensors(hass: HomeAssistant, fake_printer, monkeypatch) -> None:
    """Printing follows the print state; heating follows the target gap."""
    entry, coordinator, _ = await _setup(hass, fake_printer, monkeypatch)
    printing = _entity_id(hass, entry, "binary_sensor", "printing")
    heating = _entity_id(hass, entry, "binary_sensor", "heating")

    # fake printer: printing, nozzle 240/240 and bed 100/100
    assert hass.states.get(printing).state == "on"
    assert hass.states.get(heating).state == "off"

    warming = _status(8, 2509, nozzle_target=240.0, bed_temp=40.0, bed_target=100.0)
    warming.nozzle_temp = 120.0
    await _refresh(hass, coordinator, warming)
    assert hass.states.get(heating).state == "on"

    # paused is not running
    await _refresh(hass, coordinator, _status(8, 2509, nozzle_target=240.0))
    assert hass.states.get(printing).state == "off"


async def test_number_entities_set_targets(hass: HomeAssistant, monkeypatch) -> None:
    """The number entities send the target and reject out-of-range values."""
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

    bed = {"v": 0}

    async def handle(reader, writer):
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.decode().strip()
            if cmd.startswith("M140 S"):
                bed["v"] = int(cmd[6:])
            if cmd in ("M105", "M115"):
                writer.write(
                    f"ok\nT:25 /0 B:24 /{bed['v']} T0:25 /0\r\nWIFI:-57\r\n".encode()
                )
            else:
                writer.write(b"ok\r\n")
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    entry, coordinator, _ = await _setup(hass, port, monkeypatch)
    number = _entity_id(hass, entry, "number", "bed_target_set")
    assert number is not None

    await hass.services.async_call(
        "number", "set_value", {"entity_id": number, "value": 55}, blocking=True
    )
    assert bed["v"] == 55
    assert float(hass.states.get(number).state) == 55

    with pytest.raises((ServiceValidationError, HomeAssistantError, ValueError)):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": number, "value": 120}, blocking=True
        )
    assert bed["v"] == 55
    server.close()


async def test_reported_state_drives_events(hass: HomeAssistant, fake_printer, monkeypatch) -> None:
    """With M997 available the printer's own state is used, and a print that was
    nearly done is reported as finished even if M27 was reset to 0 already."""
    entry, coordinator, state_of = await _setup(hass, fake_printer, monkeypatch)
    event_entity = _entity_id(hass, entry, "event", "print_event")

    def reported(state, progress, elapsed):
        s = _status(progress, elapsed)
        s.reported_state = state
        return s

    await _refresh(hass, coordinator, reported("idle", 0, 0), reported("printing", 50, 3000))
    assert state_of("state") == "printing"
    await _refresh(hass, coordinator, reported("printing", 99, 8700))
    await _refresh(hass, coordinator, reported("idle", 0, 0))
    assert state_of("state") == "idle"
    assert hass.states.get(event_entity).attributes["event_type"] == "finished"


async def test_pause_button_rejected_when_idle(hass: HomeAssistant, fake_printer, monkeypatch) -> None:
    """Pressing pause on a printer that is not printing raises and sends no M25."""
    from custom_components.two_trees_bluer import client as client_pkg
    from homeassistant.exceptions import HomeAssistantError

    entry, coordinator, _ = await _setup(hass, fake_printer, monkeypatch)
    monkeypatch.setattr(client_pkg, "CONFIRM_INTERVAL", 0.01)
    button = _entity_id(hass, entry, "button", "pause_print")
    assert button is not None
    # fake_printer never answers M997 with a state, so pause must be refused
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )


async def test_manual_gcode_entity(hass: HomeAssistant, fake_printer, monkeypatch) -> None:
    """The text entity sends a valid line, keeps the reply and rejects bad lines."""
    from homeassistant.exceptions import HomeAssistantError

    entry, coordinator, _ = await _setup(hass, fake_printer, monkeypatch)
    registry = er.async_get(hass)
    entity_id = _entity_id(hass, entry, "text", "manual_gcode")
    assert entity_id is not None
    # disabled by default: enable it like a user would, then reload
    assert registry.async_get(entity_id).disabled_by is not None
    registry.async_update_entity(entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "text", "set_value", {"entity_id": entity_id, "value": "m105"}, blocking=True
    )
    assert hass.states.get(entity_id).state == "M105"
    assert "reply" in hass.states.get(entity_id).attributes

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "text", "set_value", {"entity_id": entity_id, "value": "M997"}, blocking=True
        )
    assert hass.states.get(entity_id).state == "M105"
