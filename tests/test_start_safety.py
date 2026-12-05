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

from custom_components.therabody_goggles.const import BUTTON_SETTLE_SECONDS, LET_GO_SECONDS
from helpers import add_goggles, later, remove, settle, value
from test_sessions import coordinator, press, start_session, turn_on


async def test_second_start_while_running_is_not_sent(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await turn_on(hass)
    # The switch is on; asking again (an automation, a second tap) must not send the session again.
    with pytest.raises(HomeAssistantError, match="already running"):
        await turn_on(hass)
    with pytest.raises(HomeAssistantError, match="already running"):
        await start_session(hass, heat="high")
    assert len(goggles.starts) == 1 and goggles.stores_written() == 1
    assert goggles.session["heat"] == 37
    await remove(hass, entry)


async def test_second_start_while_a_button_session_runs(hass: HomeAssistant, goggles) -> None:
    """Started with their own button and not yet seen: the fresh read before a start finds it."""
    entry = await add_goggles(hass)
    goggles.session_unannounced(1)
    with pytest.raises(HomeAssistantError, match="already running"):
        await turn_on(hass)
    assert goggles.starts == [] and goggles.stores_written() == 0
    assert value(hass, "switch", "session") == STATE_ON
    await remove(hass, entry)


async def test_two_starts_at_once_send_one(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    c = coordinator(hass)
    results = await asyncio.gather(c.async_start_session(), c.async_start_session(), return_exceptions=True)
    await settle(hass)
    assert len(goggles.starts) == 1
    assert sum(isinstance(r, HomeAssistantError) for r in results) == 1
    await remove(hass, entry)


async def test_lost_answer_to_a_start_shows_the_truth_and_is_not_resent(hass: HomeAssistant, goggles,
                                                                        quick_timeouts) -> None:
    """The goggles started but their answer was lost: the switch must show the session, and a retry send nothing."""
    entry = await add_goggles(hass)
    goggles.drop_next.add(0x02)
    with pytest.raises(HomeAssistantError, match="no reply"):
        await turn_on(hass)
    assert goggles.running
    assert value(hass, "switch", "session") == STATE_ON
    with pytest.raises(HomeAssistantError, match="already running"):
        await turn_on(hass)
    assert len(goggles.starts) == 1
    await remove(hass, entry)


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


async def test_press_then_lost_link_starts_nothing(hass: HomeAssistant, goggles, clock) -> None:
    """A press Home Assistant heard just before the link dropped is not acted on over a new link."""
    entry = await add_goggles(hass)
    goggles.press_power(1)
    await settle(hass)
    goggles.drop_link()
    await settle(hass)
    await later(hass, clock, BUTTON_SETTLE_SECONDS + 0.1)
    assert goggles.starts == [] and goggles.stores_written() == 0
    # The press still reaches automations.
    assert value(hass, "event", "power_button") != "unknown"
    await remove(hass, entry)


async def test_let_go_means_no_connect_at_all(hass: HomeAssistant, goggles, clock) -> None:
    """After a double press, nothing reconnects until the wait is over: not an advert and not a poll. A poll that
    connected would own the power button again, and the press meant to switch them off would start a session."""
    entry = await add_goggles(hass)
    await turn_on(hass)
    await press(hass, goggles, clock, 2)
    assert not goggles.connected
    for _ in range(int(LET_GO_SECONDS // 30) - 1):
        await later(hass, clock, 30)
        coordinator(hass).check_presence()
        await settle(hass)
        assert not goggles.connected
    # Their own button works now: a press switches them off.
    goggles.press_power(1)
    assert not goggles.awake
    assert len(goggles.starts) == 1
    await remove(hass, entry)


async def test_let_go_still_allows_a_start_that_is_asked_for(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    await press(hass, goggles, clock, 2)
    await turn_on(hass)
    assert len(goggles.starts) == 1 and goggles.running
    await remove(hass, entry)


@pytest.mark.parametrize("presses", [1, 2])
async def test_a_count_already_there_when_the_link_comes_up_starts_nothing(hass: HomeAssistant, goggles, clock,
                                                                           presses) -> None:
    """Whether real goggles ever hold a press count from before the connect (the press that woke them, say) wasn't
    seen. If they do, the first status on a new link would read as a fresh press, and one press starts a session. Each
    link's first status is taken as where the count stands, not as a press."""
    goggles.clicks = presses
    entry = await add_goggles(hass)
    await later(hass, clock, BUTTON_SETTLE_SECONDS + 0.1)
    assert goggles.starts == [] and goggles.connected
    assert value(hass, "event", "power_button") == "unknown"
    # The same on a later link.
    goggles.drop_link()
    await settle(hass)
    goggles.clicks = 1
    await later(hass, clock, 31)
    entry.runtime_data.check_presence()
    await settle(hass)
    await later(hass, clock, BUTTON_SETTLE_SECONDS + 0.1)
    assert goggles.connects == 2 and goggles.starts == []
    # A real press after that still works.
    goggles.clicks_expire()
    await settle(hass)
    await press(hass, goggles, clock)
    assert len(goggles.starts) == 1
    await remove(hass, entry)
