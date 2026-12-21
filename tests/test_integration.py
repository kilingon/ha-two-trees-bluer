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
