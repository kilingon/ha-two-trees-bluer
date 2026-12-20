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
