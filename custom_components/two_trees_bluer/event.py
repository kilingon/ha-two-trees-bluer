"""Print events for Two Trees Bluer v3."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import EVENT_TYPES
from .coordinator import BluerConfigEntry, BluerCoordinator
from .entity import BluerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the print event entity."""
    async_add_entities([BluerPrintEvent(entry.runtime_data)])


class BluerPrintEvent(BluerEntity, EventEntity):
    """Fires when a print starts, pauses, resumes, finishes or stops."""

    _attr_translation_key = "print_event"
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator: BluerCoordinator) -> None:
        """Initialize the event entity."""
        super().__init__(coordinator, "print_event")
        # Events that happened before this entity existed are not replayed.
        self._seen_event_id = coordinator.event_id

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire the event once when the coordinator reports a new one."""
        coordinator = self.coordinator
        if coordinator.event_id != self._seen_event_id and coordinator.last_event:
            self._seen_event_id = coordinator.event_id
            event_type, attributes = coordinator.last_event
            self._trigger_event(event_type, attributes)
        self.async_write_ha_state()
