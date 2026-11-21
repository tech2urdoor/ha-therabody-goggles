"""Sensors."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (RestoreSensor, SensorDeviceClass, SensorEntity, SensorEntityDescription,
                                             SensorStateClass)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as P
from .const import HEAT_LEVELS, VIBRATION_LEVELS
from .entity import GogglesEntity


@dataclass(frozen=True, kw_only=True)
class GogglesSensorDescription(SensorEntityDescription):
    value: Callable[[P.Status], object]


SENSORS = [
    GogglesSensorDescription(key="battery", device_class=SensorDeviceClass.BATTERY, native_unit_of_measurement=PERCENTAGE,
                             state_class=SensorStateClass.MEASUREMENT, value=lambda s: s.battery),
    GogglesSensorDescription(key="mode", device_class=SensorDeviceClass.ENUM,
                             options=["off", "smart_relax", "focus", "sleep", "unknown"], value=lambda s: s.mode),
    GogglesSensorDescription(key="elapsed", device_class=SensorDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.SECONDS,
                             value=lambda s: s.elapsed if s.running else 0),
    GogglesSensorDescription(key="heat_temperature", device_class=SensorDeviceClass.TEMPERATURE,
                             native_unit_of_measurement=UnitOfTemperature.CELSIUS, value=lambda s: s.heat_temperature if s.heat_on else 0),
    GogglesSensorDescription(key="heat_level", device_class=SensorDeviceClass.ENUM, options=[*HEAT_LEVELS, "unknown"],
                             icon="mdi:heat-wave", value=lambda s: P.heat_level(s, HEAT_LEVELS)),
    GogglesSensorDescription(key="vibration_level", device_class=SensorDeviceClass.ENUM,
                             options=[*VIBRATION_LEVELS, "unknown"], icon="mdi:vibrate",
                             value=lambda s: P.vibration_level(s, VIBRATION_LEVELS)),
    GogglesSensorDescription(key="active_chamber", entity_category=EntityCategory.DIAGNOSTIC, value=lambda s: s.active_chamber),
    GogglesSensorDescription(key="error", device_class=SensorDeviceClass.ENUM, entity_category=EntityCategory.DIAGNOSTIC,
                             options=list(P.ERRORS.values()) + ["unknown"], value=lambda s: s.error),
]


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([*((GogglesBatterySensor if d.key == "battery" else GogglesSensor)(c, d) for d in SENSORS),
                        GogglesHeartRateSensor(c, "heart_rate", "bpm"), GogglesHeartRateSensor(c, "hrv", UnitOfTime.MILLISECONDS)])


class GogglesSensor(GogglesEntity, SensorEntity):
    entity_description: GogglesSensorDescription

    def __init__(self, coordinator, description: GogglesSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        return None if self.coordinator.data is None else self.entity_description.value(self.coordinator.data)


class GogglesBatterySensor(GogglesSensor, RestoreSensor):
    """After a restart with the goggles asleep, show the last reading rather than unknown."""

    _restored = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None:
            self._restored = last.native_value

    @property
    def native_value(self):
        return self._restored if self.coordinator.data is None else self.coordinator.data.battery


class GogglesHeartRateSensor(GogglesEntity, SensorEntity):
    """Heart rate or HRV (RMSSD), streamed while a session runs and the goggles are worn; unknown otherwise."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, key: str, unit: str) -> None:
        super().__init__(coordinator, key)
        self._key = key
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = "mdi:heart-pulse" if key == "heart_rate" else "mdi:heart-flash"
        if key == "hrv":
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_suggested_display_precision = 0

    @property
    def native_value(self):
        return self.coordinator.heart_rate if self._key == "heart_rate" else self.coordinator.hrv
