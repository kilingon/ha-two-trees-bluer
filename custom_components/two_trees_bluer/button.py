"""Print control and motion buttons for Two Trees Bluer v3."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import (
    COMMAND_CANCEL,
    COMMAND_FAN_OFF,
    COMMAND_FAN_ON,
    COMMAND_HOME,
    COMMAND_HOME_X,
    COMMAND_HOME_Y,
    COMMAND_HOME_Z,
    COMMAND_MOTORS_OFF,
    COMMAND_PAUSE,
    COMMAND_RESUME,
    PRESETS,
    BluerCommandError,
    BluerConnectionError,
)
from .coordinator import BluerConfigEntry, BluerCoordinator
from .entity import BluerEntity


@dataclass(frozen=True, kw_only=True)
class BluerButtonDescription(ButtonEntityDescription):
    """Describe a print control button."""

    command: str
    kind: str = "print"  # "print", "motion" or "preset"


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
    # Move the machine, so they only work while it is idle.
    BluerButtonDescription(
        key="home_all", translation_key="home_all", command=COMMAND_HOME, kind="motion"
    ),
    *(
        BluerButtonDescription(
            key=key, translation_key=key, command=command, kind="motion"
        )
        for key, command in (
            ("home_x", COMMAND_HOME_X),
            ("home_y", COMMAND_HOME_Y),
            ("home_z", COMMAND_HOME_Z),
            ("fan_on", COMMAND_FAN_ON),
            ("fan_off", COMMAND_FAN_OFF),
        )
    ),
    *(
        BluerButtonDescription(
            key=key, translation_key=key, command=key, kind="preset"
        )
        for key in PRESETS
    ),
    BluerButtonDescription(
        key="motors_off",
        translation_key="motors_off",
        command=COMMAND_MOTORS_OFF,
        kind="motion",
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
            client = self.coordinator.client
            kind = self.entity_description.kind
            if kind == "motion":
                await client.async_motion_command(self.entity_description.command)
            elif kind == "preset":
                await client.async_apply_preset(self.entity_description.command)
            else:
                await client.async_print_command(self.entity_description.command)
        except (BluerCommandError, BluerConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
