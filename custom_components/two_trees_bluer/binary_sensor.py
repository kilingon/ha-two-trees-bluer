"""Binary sensors for Two Trees Bluer v3."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import STATE_PRINTING, PrinterStatus, is_heating
from .coordinator import BluerConfigEntry, BluerCoordinator
from .entity import BluerEntity


@dataclass(frozen=True, kw_only=True)
class BluerBinarySensorDescription(BinarySensorEntityDescription):
    """Describe a Bluer binary sensor."""

    is_on_fn: Callable[[PrinterStatus], bool | None]


BINARY_SENSORS: tuple[BluerBinarySensorDescription, ...] = (
    BluerBinarySensorDescription(
        key="printing",
        translation_key="printing",
        device_class=BinarySensorDeviceClass.RUNNING,
        # A paused print is not "running".
        is_on_fn=lambda s: None if s.state is None else s.state == STATE_PRINTING,
    ),
    BluerBinarySensorDescription(
        key="heating",
        translation_key="heating",
        device_class=BinarySensorDeviceClass.HEAT,
        is_on_fn=is_heating,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Bluer binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(BluerBinarySensor(coordinator, desc) for desc in BINARY_SENSORS)


class BluerBinarySensor(BluerEntity, BinarySensorEntity):
    """A binary sensor derived from the printer status."""

    entity_description: BluerBinarySensorDescription

    def __init__(
        self, coordinator: BluerCoordinator, description: BluerBinarySensorDescription
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return whether the condition is true."""
        return self.entity_description.is_on_fn(self.coordinator.data)
