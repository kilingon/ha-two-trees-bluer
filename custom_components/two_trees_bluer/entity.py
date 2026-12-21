"""Base entity for Two Trees Bluer v3."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BluerCoordinator


class BluerEntity(CoordinatorEntity[BluerCoordinator]):
    """Common base: one device per config entry, unique id from the entity key."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: BluerCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Two Trees Bluer v3",
            manufacturer="Two Trees",
            model="Bluer v3",
        )
