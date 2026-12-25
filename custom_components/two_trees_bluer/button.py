"""Pause, resume and cancel buttons for Two Trees Bluer v3."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import (
    COMMAND_CANCEL,
    COMMAND_PAUSE,
    COMMAND_RESUME,
    BluerCommandError,
    BluerConnectionError,
)
from .coordinator import BluerConfigEntry, BluerCoordinator
from .entity import BluerEntity


@dataclass(frozen=True, kw_only=True)
class BluerButtonDescription(ButtonEntityDescription):
    """Describe a print control button."""

    command: str


BUTTONS: tuple[BluerButtonDescription, ...] = (
    BluerButtonDescription(
        key="pause_print", translation_key="pause_print", command=COMMAND_PAUSE
    ),
    BluerButtonDescription(
        key="resume_print", translation_key="resume_print", command=COMMAND_RESUME
    ),
    # Ends the print for good, so it is off until the user enables it.
    BluerButtonDescription(
        key="cancel_print",
        translation_key="cancel_print",
        command=COMMAND_CANCEL,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the print control buttons."""
    coordinator = entry.runtime_data
    async_add_entities(BluerButton(coordinator, d) for d in BUTTONS)


class BluerButton(BluerEntity, ButtonEntity):
    """Pause, resume or cancel the current print."""

    entity_description: BluerButtonDescription

    def __init__(
        self, coordinator: BluerCoordinator, description: BluerButtonDescription
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Send the command and wait for the printer to confirm."""
        try:
            await self.coordinator.client.async_print_command(
                self.entity_description.command
            )
        except (BluerCommandError, BluerConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
