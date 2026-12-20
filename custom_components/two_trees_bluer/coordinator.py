"""Data update coordinator for Two Trees Bluer v3."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import BluerClient, BluerConnectionError, PrinterStatus, derive_state
from .const import DOMAIN, SCAN_INTERVAL_SECONDS

_LOGGER = logging.getLogger(__name__)

type BluerConfigEntry = ConfigEntry[BluerCoordinator]


class BluerCoordinator(DataUpdateCoordinator[PrinterStatus]):
    """Poll the printer and infer its print state."""

    config_entry: BluerConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: BluerConfigEntry, client: BluerClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.client = client
        self._last_elapsed: int | None = None

    async def _async_update_data(self) -> PrinterStatus:
        """Fetch the latest status from the printer."""
        try:
            status = await self.client.async_get_status()
        except BluerConnectionError as err:
            self._last_elapsed = None
            raise UpdateFailed(str(err)) from err

        status.state = derive_state(status, self._last_elapsed)
        self._last_elapsed = status.elapsed_seconds
        return status
