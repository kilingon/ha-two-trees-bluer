"""Manual G-code entity for Two Trees Bluer v3."""

from __future__ import annotations

from homeassistant.components.text import TextEntity, TextEntityDescription, TextMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import MAX_GCODE_LENGTH, BluerCommandError, BluerConnectionError
from .coordinator import BluerConfigEntry, BluerCoordinator
from .entity import BluerEntity

DESCRIPTION = TextEntityDescription(
    key="manual_gcode",
    translation_key="manual_gcode",
    # A raw G-code line is powerful, so this entity is off until it is enabled.
    entity_registry_enabled_default=False,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the manual G-code entity."""
    async_add_entities([BluerGcodeText(entry.runtime_data)])


class BluerGcodeText(BluerEntity, TextEntity):
    """Send one G-code line; the state is the last line sent."""

    entity_description = DESCRIPTION
    _attr_native_min = 0
    _attr_native_max = MAX_GCODE_LENGTH
    _attr_mode = TextMode.TEXT

    def __init__(self, coordinator: BluerCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, DESCRIPTION.key)
        self._last_command = ""
        self._last_reply = ""

    @property
    def native_value(self) -> str:
        """Return the last line sent."""
        return self._last_command

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Return the printer's reply to the last line."""
        return {"reply": self._last_reply}

    async def async_set_value(self, value: str) -> None:
        """Validate and send the line, then keep the printer's reply."""
        try:
            reply = await self.coordinator.client.async_send_gcode(value)
        except (BluerCommandError, BluerConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        self._last_command = value.strip().upper()
        self._last_reply = reply
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()
