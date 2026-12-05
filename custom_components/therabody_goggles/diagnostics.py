"""What to attach to a bug report. The goggles' address, the entry's title and anything about the wearer are left
out: no heart rate, HRV or whether they are being worn."""
from __future__ import annotations

import dataclasses
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .coordinator import GogglesCoordinator


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry[GogglesCoordinator]) -> dict[str, Any]:
    coordinator = entry.runtime_data
    client = coordinator.client
    return {
        "firmware": client.firmware,
        "status": dataclasses.asdict(coordinator.data) if coordinator.data is not None else None,
        "settings": dict(coordinator.settings),
        "connected": client.connected,
        "awake": coordinator.awake,
        "polled_asleep": coordinator.polled_asleep,
        "heart_rate_monitor_active": coordinator.monitor_active,
        "heart_rate_streaming": client.heart_rate_streaming,
        "last_read_worked": coordinator.last_update_success,
        "read_every_seconds": coordinator.update_interval.total_seconds() if coordinator.update_interval else None,
    }
