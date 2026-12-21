"""Data update coordinator for Two Trees Bluer v3."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import (
    STATE_PAUSED,
    STATE_PRINTING,
    BluerClient,
    BluerConnectionError,
    PrinterStatus,
    RemainingTimeEstimator,
    carry_forward,
    derive_state,
)
from .const import DOMAIN, MAX_STALE_POLLS, RETRY_DELAY, SCAN_INTERVAL_SECONDS

_LOGGER = logging.getLogger(__name__)

type BluerConfigEntry = ConfigEntry[BluerCoordinator]


class BluerCoordinator(DataUpdateCoordinator[PrinterStatus]):
    """Poll the printer, infer its print state and estimate the time left."""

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
        self._last_status: PrinterStatus | None = None
        self._last_elapsed: int | None = None
        self._missing: dict[str, int] = {}
        self._failed_polls = 0
        self._estimator = RemainingTimeEstimator()

    def _reset_tracking(self) -> None:
        """Forget everything learned about the current print."""
        self._last_status = None
        self._last_elapsed = None
        self._missing.clear()
        self._failed_polls = 0
        self._estimator.reset()

    async def _async_fetch(self) -> PrinterStatus:
        """Query the printer, retrying once if the first attempt fails."""
        try:
            return await self.client.async_get_status()
        except BluerConnectionError as err:
            _LOGGER.debug("Poll failed (%s), retrying once", err)
            await asyncio.sleep(RETRY_DELAY)
            return await self.client.async_get_status()

    async def _async_update_data(self) -> PrinterStatus:
        """Fetch the latest status from the printer."""
        try:
            status = await self._async_fetch()
        except BluerConnectionError as err:
            self._failed_polls += 1
            if self._last_status is not None and self._failed_polls <= MAX_STALE_POLLS:
                _LOGGER.debug(
                    "Printer not reachable (%s), keeping last data (%d/%d)",
                    err,
                    self._failed_polls,
                    MAX_STALE_POLLS,
                )
                return self._last_status
            self._reset_tracking()
            raise UpdateFailed(str(err)) from err

        self._failed_polls = 0
        carried = carry_forward(status, self._last_status, self._missing)

        # A carried-over elapsed time would look like a stalled timer (paused).
        elapsed_is_fresh = "elapsed_seconds" not in carried
        status.state = derive_state(
            status, self._last_elapsed if elapsed_is_fresh else None
        )
        if elapsed_is_fresh:
            self._last_elapsed = status.elapsed_seconds

        if status.state in (STATE_PRINTING, STATE_PAUSED):
            status.remaining_seconds = self._estimator.update(
                status.progress, status.elapsed_seconds
            )
        else:
            self._estimator.reset()

        self._last_status = status
        return status
