"""Session switch and the start_session action."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CUSTOM_CHAMBERS, CUSTOM_MOTORS, DURATION_MAX, DURATION_MIN, HEAT_LEVELS, MODES, MONITOR_KEY, POWER_BUTTON_KEY, VIBRATION_LEVELS
from .entity import GogglesEntity, GogglesSettingEntity
from .protocol import CHAMBER_ORDERS

START_SCHEMA = {
    vol.Optional("mode"): vol.In(MODES),
    vol.Optional("heat"): vol.In(list(HEAT_LEVELS)),
    vol.Optional("vibration"): vol.In(list(VIBRATION_LEVELS)),
    vol.Optional("duration"): vol.All(vol.Coerce(int), vol.Range(min=DURATION_MIN, max=DURATION_MAX)),
    # A routine of your own: replace parts of the mode's air pattern and pick vibration motors. The built-in patterns
    # use 4-6 s; 2-10 s stays near that until longer holds are tried.
    vol.Optional("air_chambers"): vol.All(cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=1, max=3))], vol.Length(min=1)),
    vol.Optional("chamber_order"): vol.In(CHAMBER_ORDERS),
    vol.Optional("inflate_seconds"): vol.All(vol.Coerce(int), vol.Range(min=2, max=10)),
    vol.Optional("hold_seconds"): vol.All(vol.Coerce(int), vol.Range(min=2, max=10)),
    vol.Optional("release_seconds"): vol.All(vol.Coerce(int), vol.Range(min=2, max=10)),
    vol.Optional("vibration_motors"): vol.All(cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=1, max=4))], vol.Length(min=1)),
}


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([GogglesSession(entry.runtime_data), GogglesMonitor(entry.runtime_data),
                        GogglesSettingSwitch(entry.runtime_data, POWER_BUTTON_KEY),
                        *(GogglesSettingSwitch(entry.runtime_data, k, config=False) for k in CUSTOM_CHAMBERS + CUSTOM_MOTORS)])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service("start_session", START_SCHEMA, "async_start_session")


class GogglesSession(GogglesEntity, SwitchEntity):
    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "session")

    @property
    def is_on(self):
        return None if self.coordinator.data is None else self.coordinator.data.running

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_start_session()

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_stop_session()

    async def async_start_session(self, **kwargs) -> None:
        await self.coordinator.async_start_session(**kwargs)


class GogglesMonitor(GogglesSettingEntity, SwitchEntity, RestoreEntity):
    """Stream heart rate whenever the goggles are awake and worn, not only during sessions."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, MONITOR_KEY)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self.coordinator.settings[MONITOR_KEY] = last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.coordinator.monitor_enabled

    @property
    def extra_state_attributes(self):
        return {"streaming": self.coordinator.monitor_active}

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_monitor(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_monitor(False)


class GogglesSettingSwitch(GogglesSettingEntity, SwitchEntity, RestoreEntity):
    """A plain on/off setting kept in Home Assistant: here, whether one press of the power button starts or stops a
    session (on), or only fires the Power button event for automations (off)."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, key: str, config: bool = True) -> None:
        super().__init__(coordinator, key)
        self._key = key
        if not config:
            self._attr_entity_category = None  # routine settings sit with the session controls

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self.coordinator.settings[self._key] = last.state == "on"

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.settings.get(self._key, True))

    async def async_turn_on(self, **kwargs) -> None:
        self.coordinator.settings[self._key] = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self.coordinator.settings[self._key] = False
        self.async_write_ha_state()
