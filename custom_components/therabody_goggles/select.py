"""Session setting selects."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import HEAT_LEVELS, MODES, VIBRATION_LEVELS
from .entity import GogglesSettingEntity
from .protocol import CHAMBER_ORDERS

SELECTS = [("mode", MODES), ("heat", list(HEAT_LEVELS)), ("vibration", list(VIBRATION_LEVELS))]
CUSTOM_SELECTS = [("custom_order", CHAMBER_ORDERS)]


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([*(GogglesSelect(c, k, opts) for k, opts in SELECTS),
                        *(GogglesSelect(c, k, opts, prefix="") for k, opts in CUSTOM_SELECTS)])


class GogglesSelect(GogglesSettingEntity, SelectEntity, RestoreEntity):
    def __init__(self, coordinator, key, options, prefix: str = "session_") -> None:
        super().__init__(coordinator, f"{prefix}{key}")
        self._key = key
        self._attr_options = options

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in self._attr_options:
            self.coordinator.settings[self._key] = last.state

    @property
    def current_option(self) -> str:
        return self.coordinator.settings[self._key]

    async def async_select_option(self, option: str) -> None:
        self.coordinator.settings[self._key] = option
        self.async_write_ha_state()
