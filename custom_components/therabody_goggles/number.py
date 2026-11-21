"""Session duration."""
from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CUSTOM_SECONDS_MAX, CUSTOM_SECONDS_MIN, CUSTOM_TIMES, DURATION_MAX, DURATION_MIN
from .entity import GogglesSettingEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([GogglesDuration(c), *(GogglesCustomSeconds(c, k) for k in CUSTOM_TIMES)])


class GogglesDuration(GogglesSettingEntity, RestoreNumber):
    _attr_native_min_value = DURATION_MIN
    _attr_native_max_value = DURATION_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "session_duration")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self.coordinator.settings["duration"] = int(last.native_value)

    @property
    def native_value(self) -> float:
        return self.coordinator.settings["duration"]

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.settings["duration"] = int(value)
        self.async_write_ha_state()


class GogglesCustomSeconds(GogglesSettingEntity, RestoreNumber):
    """Seconds each air chamber inflates, holds or releases in the Custom routine."""

    _attr_native_min_value = CUSTOM_SECONDS_MIN
    _attr_native_max_value = CUSTOM_SECONDS_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator, key: str) -> None:
        super().__init__(coordinator, key)
        self._key = key

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self.coordinator.settings[self._key] = int(last.native_value)

    @property
    def native_value(self) -> float:
        return self.coordinator.settings[self._key]

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.settings[self._key] = int(value)
        self.async_write_ha_state()
