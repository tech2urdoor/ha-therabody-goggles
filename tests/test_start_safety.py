"""Paths where a start could go out twice, after the link dropped, or without anyone asking.

Each of these was a defect the pretend goggles showed; the test stays so it can't come back.
"""
from __future__ import annotations

import asyncio

import pytest
from bleak.exc import BleakError
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.therabody_goggles.const import BUTTON_SETTLE_SECONDS, DOMAIN, LET_GO_SECONDS
from helpers import add_goggles, call, entity_id, later, remove, settle, value
from test_sessions import coordinator, press, start_session, turn_on


async def test_connect_failure_is_a_clean_error(hass: HomeAssistant, goggles) -> None:
    """Advertising but the connect fails: the action says so, rather than raising a bare Bluetooth error."""
    entry = await add_goggles(hass)
    goggles.drop_link()
    await settle(hass)
    goggles.connect_failures = 1
    with pytest.raises(HomeAssistantError, match="connect failed"):
        await turn_on(hass)
    assert goggles.starts == []
    await remove(hass, entry)



async def test_write_failure_is_a_clean_error(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)

    async def broken(uuid, data, response=False):
        raise BleakError("write failed")
    goggles.client.write_gatt_char = broken
    with pytest.raises(HomeAssistantError, match="write failed"):
        await turn_on(hass)
    assert goggles.starts == []
    await remove(hass, entry)
