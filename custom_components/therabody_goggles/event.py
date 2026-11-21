"""The goggles' power button, as an event for automations.

While Home Assistant is connected, a short press of the power button doesn't act on the goggles: they report it
(status byte 13: 1 single, 2 double...) and leave it to whatever is connected. So it only fires while connected, which the
heart-rate monitor keeps true while they're worn.
"""
from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import GogglesSettingEntity

EVENT_TYPES = ["single_press", "double_press", "triple_press", "multi_press"]


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([GogglesPowerButton(entry.runtime_data)])


class GogglesPowerButton(GogglesSettingEntity, EventEntity):
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "power_button")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.add_button_listener(self._pressed))

    @callback
    def _pressed(self, clicks: int) -> None:
        self._trigger_event(EVENT_TYPES[min(clicks, 4) - 1], {"presses": clicks})
        self.async_write_ha_state()
