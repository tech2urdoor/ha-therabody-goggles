"""Base entity."""
from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import GogglesCoordinator


class GogglesEntity(CoordinatorEntity[GogglesCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: GogglesCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            manufacturer=MANUFACTURER, model="SmartGoggles", name=coordinator.config_entry.title,
            sw_version=coordinator.client.firmware,
        )


class GogglesSettingEntity(GogglesEntity):
    """Session settings live in HA, so they stay available when the goggles are out of range."""

    @property
    def available(self) -> bool:
        return True
