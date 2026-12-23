"""Heater target numbers for Two Trees Bluer v3."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import (
    MAX_TARGETS,
    TARGET_BED,
    TARGET_NOZZLE,
    BluerCommandError,
    BluerConnectionError,
    PrinterStatus,
)
from .coordinator import BluerConfigEntry, BluerCoordinator
from .entity import BluerEntity


@dataclass(frozen=True, kw_only=True)
class BluerNumberDescription(NumberEntityDescription):
    """Describe a heater target number."""

    heater: str
    value_fn: Callable[[PrinterStatus], float | None]


NUMBERS: tuple[BluerNumberDescription, ...] = (
    BluerNumberDescription(
        key="bed_target_set",
        translation_key="bed_target_set",
        heater=TARGET_BED,
        value_fn=lambda s: s.bed_target,
        native_max_value=MAX_TARGETS[TARGET_BED],
    ),
    BluerNumberDescription(
        key="nozzle_target_set",
        translation_key="nozzle_target_set",
        heater=TARGET_NOZZLE,
        value_fn=lambda s: s.nozzle_target,
        native_max_value=MAX_TARGETS[TARGET_NOZZLE],
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the heater target numbers."""
    coordinator = entry.runtime_data
    async_add_entities(BluerNumber(coordinator, d) for d in NUMBERS)


class BluerNumber(BluerEntity, NumberEntity):
    """A heater target temperature that can be changed."""

    entity_description: BluerNumberDescription
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = 0
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: BluerCoordinator, description: BluerNumberDescription
    ) -> None:
        """Initialize the number."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        """Return the target the printer last reported."""
        return self.entity_description.value_fn(self.coordinator.data)

    async def async_set_native_value(self, value: float) -> None:
        """Send the new target to the printer and confirm it."""
        try:
            await self.coordinator.client.async_set_target(
                self.entity_description.heater, value
            )
        except (BluerCommandError, BluerConnectionError) as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
