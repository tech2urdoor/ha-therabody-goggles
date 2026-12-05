"""Shared steps for the Home Assistant tests."""
from __future__ import annotations

from datetime import timedelta

from fake_goggles import ADDRESS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.therabody_goggles.const import DOMAIN

TITLE = "SmartGoggles 1234"


async def add_goggles(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={"address": ADDRESS}, unique_id=ADDRESS, title=TITLE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def remove(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{ADDRESS}_{key}")
    assert found, f"no {platform} entity for {key}"
    return found


def state(hass: HomeAssistant, platform: str, key: str):
    return hass.states.get(entity_id(hass, platform, key))


def value(hass: HomeAssistant, platform: str, key: str) -> str:
    return state(hass, platform, key).state


async def settle(hass: HomeAssistant) -> None:
    """Let the pretend goggles' answers and pushed frames arrive."""
    for _ in range(3):
        await hass.async_block_till_done(wait_background_tasks=True)


async def later(hass: HomeAssistant, clock, seconds: float) -> None:
    """Move Home Assistant's timers and the coordinator's clock on together."""
    clock.now += seconds
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await settle(hass)


async def call(hass: HomeAssistant, domain: str, service: str, target: str, **data) -> None:
    await hass.services.async_call(domain, service, {"entity_id": target, **data}, blocking=True)
    await settle(hass)
