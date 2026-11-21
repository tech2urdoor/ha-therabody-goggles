"""Binary sensors."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import GogglesEntity, GogglesSettingEntity

BINARY = [
    ("charging", BinarySensorDeviceClass.BATTERY_CHARGING, lambda s: s.charging),
    ("running", BinarySensorDeviceClass.RUNNING, lambda s: s.running),
    ("heat", BinarySensorDeviceClass.HEAT, lambda s: s.heat_on),
    ("vibration", BinarySensorDeviceClass.VIBRATION, lambda s: s.motors_on != 0),
]


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([*(GogglesBinary(c, k, dc, fn) for k, dc, fn in BINARY),
                        GogglesPresence(c, "awake", lambda co: co.awake, "mdi:sleep-off"),
                        GogglesPresence(c, "worn", lambda co: co.worn, "mdi:sunglasses")])


class GogglesBinary(GogglesEntity, BinarySensorEntity):
    def __init__(self, coordinator, key, device_class, fn) -> None:
        super().__init__(coordinator, key)
        self._attr_device_class = device_class
        self._fn = fn

    @property
    def is_on(self):
        return None if self.coordinator.data is None else self._fn(self.coordinator.data)


class GogglesPresence(GogglesSettingEntity, BinarySensorEntity):
    """Awake (advertising or connected) and Worn (a pulse while streaming). Available while they sleep: off is the answer."""

    def __init__(self, coordinator, key, fn, icon) -> None:
        super().__init__(coordinator, key)
        self._fn = fn
        self._attr_icon = icon

    @property
    def is_on(self):
        return self._fn(self.coordinator)
