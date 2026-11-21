"""Therabody SmartGoggles over local Bluetooth."""
from __future__ import annotations

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .const import PRESENCE_CHECK_INTERVAL
from .coordinator import GogglesCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.EVENT, Platform.NUMBER, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]

type GogglesConfigEntry = ConfigEntry[GogglesCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: GogglesConfigEntry) -> bool:
    coordinator = GogglesCoordinator(hass, entry)
    entry.runtime_data = coordinator

    @callback
    def _seen(_info, _change) -> None:
        coordinator.advertisement_seen()

    entry.async_on_unload(bluetooth.async_register_callback(
        hass, _seen, bluetooth.BluetoothCallbackMatcher(address=entry.unique_id, connectable=True),
        bluetooth.BluetoothScanningMode.PASSIVE))
    entry.async_on_unload(async_track_time_interval(hass, coordinator.check_presence, PRESENCE_CHECK_INTERVAL))
    # Don't block setup on the goggles being reachable; entities show unavailable until the first good poll.
    await coordinator.async_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GogglesConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_shutdown()
    return ok
