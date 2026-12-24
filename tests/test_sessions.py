"""Starting and stopping sessions, from the switch, the start_session action and the goggles' power button.

A session heats the goggles to as much as 43 °C and presses air near the eyes, so these tests count every start the
pretend goggles are sent. A start must go out once, only when asked, and only over a link that holds.
"""
from __future__ import annotations

import pytest
import voluptuous as vol
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.therabody_goggles import coordinator as coordinator_module
from custom_components.therabody_goggles.const import BUTTON_SETTLE_SECONDS, DOMAIN
from helpers import add_goggles, call, entity_id, later, remove, settle, state, value

SMART_RELAX_LOW = bytes([0x81, 0b101, 0, 5, 5, 5, 37, 50, 50, 50, 50, 15])


def coordinator(hass: HomeAssistant):
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    return entry.runtime_data


async def turn_on(hass: HomeAssistant) -> None:
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "session"))


async def turn_off(hass: HomeAssistant) -> None:
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "session"))


async def start_session(hass: HomeAssistant, **fields) -> None:
    await call(hass, DOMAIN, "start_session", entity_id(hass, "switch", "session"), **fields)


def sent_after(goggles, index: int) -> list[int]:
    return [t for t, _ in goggles.received[index:]]


# ---- the switch and the action ----


async def test_switch_starts_with_the_settings_then_stops(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    before = len(goggles.received)
    await turn_on(hass)
    # Read that nothing runs, store the session, then start it, each answered before the next goes.
    assert sent_after(goggles, before)[:3] == [0x03, 0x08, 0x02]
    stored = [d for t, d in goggles.received if t == 0x08]
    assert stored == [SMART_RELAX_LOW]
    assert goggles.starts == [bytes([1, 1, 1, 0, 0, 0, 0])]
    assert goggles.running
    assert value(hass, "switch", "session") == STATE_ON
    await turn_off(hass)
    assert goggles.stops == [bytes([1, 1, 0, 0, 0, 0, 0])]
    assert not goggles.running
    assert value(hass, "switch", "session") == STATE_OFF
    assert len(goggles.starts) == 1
    await remove(hass, entry)


async def test_switch_uses_the_selects_and_duration(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await call(hass, "select", "select_option", entity_id(hass, "select", "session_mode"), option="focus")
    await call(hass, "select", "select_option", entity_id(hass, "select", "session_heat"), option="high")
    await call(hass, "select", "select_option", entity_id(hass, "select", "session_vibration"), option="off")
    await call(hass, "number", "set_value", entity_id(hass, "number", "session_duration"), value=20)
    await turn_on(hass)
    assert goggles.stored["type"] == 0x82 and goggles.stored["heat"] == 43
    assert goggles.stored["speeds"] == [0, 0, 0, 0] and goggles.stored["minutes"] == 20
    assert goggles.starts == [bytes([1, 2, 1, 0, 0, 0, 0])]
    await turn_off(hass)
    assert goggles.stops == [bytes([1, 2, 0, 0, 0, 0, 0])]
    await remove(hass, entry)


async def test_start_session_action_with_a_routine_of_its_own(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await start_session(hass, mode="sleep", heat="medium", vibration="high", duration=5, air_chambers=[1, 3],
                        chamber_order="3-1-2", inflate_seconds=8, hold_seconds=10, release_seconds=2,
                        vibration_motors=[2, 4])
    (stored,) = [d for t, d in goggles.received if t == 0x08]
    assert stored == bytes([0x83, 0b101, 4, 8, 10, 2, 40, 0, 90, 0, 90, 5])
    assert goggles.starts == [bytes([1, 4, 1, 0, 0, 0, 0])]
    await remove(hass, entry)


async def test_custom_routine_from_its_settings(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await call(hass, "select", "select_option", entity_id(hass, "select", "session_mode"), option="custom")
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "custom_chamber_3"))
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "custom_motor_1"))
    await call(hass, "select", "select_option", entity_id(hass, "select", "custom_order"), option="2-3-1")
    await call(hass, "number", "set_value", entity_id(hass, "number", "custom_hold"), value=9)
    await turn_on(hass)
    (stored,) = [d for t, d in goggles.received if t == 0x08]
    # Smart Relax's type; temples and nose; order 3; 5 s, hold 9 s, 5 s; low heat; motor 1 off.
    assert stored == bytes([0x81, 0b101, 3, 5, 9, 5, 37, 0, 50, 50, 50, 15])
    assert goggles.starts == [bytes([1, 1, 1, 0, 0, 0, 0])]
    # Custom isn't a mode the goggles report: the mode select stays on it while the session runs.
    assert value(hass, "select", "session_mode") == "custom"
    await remove(hass, entry)


async def test_custom_routine_with_no_motors_runs_without_vibration(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    for motor in range(1, 5):
        await call(hass, "switch", "turn_off", entity_id(hass, "switch", f"custom_motor_{motor}"))
    await start_session(hass, mode="custom", vibration="high")
    assert goggles.stored["speeds"] == [0, 0, 0, 0]
    await remove(hass, entry)


async def test_custom_routine_with_no_air_chamber_sends_nothing(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "custom_chamber_1"))
    before = len(goggles.received)
    with pytest.raises(HomeAssistantError, match="no air chamber"):
        await start_session(hass, mode="custom")
    assert 0x08 not in sent_after(goggles, before) and goggles.starts == []
    await remove(hass, entry)


@pytest.mark.parametrize("fields", [{"duration": 31}, {"duration": 0}, {"mode": "turbo"}, {"heat": "50"},
                                    {"air_chambers": [4]}, {"vibration_motors": []}, {"inflate_seconds": 11},
                                    {"chamber_order": "1-1-1"}])
async def test_start_session_action_rejects_out_of_range(hass: HomeAssistant, goggles, fields) -> None:
    entry = await add_goggles(hass)
    with pytest.raises(vol.Invalid):
        await start_session(hass, **fields)
    assert goggles.stores_written() == 0 and goggles.starts == []
    await remove(hass, entry)


# ---- refused or guarded starts ----


async def test_refused_on_the_charger(hass: HomeAssistant, goggles) -> None:
    goggles.charging = True
    entry = await add_goggles(hass)
    with pytest.raises(HomeAssistantError, match="charging. Unplug them first"):
        await turn_on(hass)
    assert len(goggles.starts) == 1 and not goggles.running
    assert value(hass, "switch", "session") == STATE_OFF
    await remove(hass, entry)


async def test_refused_off_the_charger(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    goggles.refuse_start = True
    with pytest.raises(HomeAssistantError, match="^The goggles refused to start$"):
        await turn_on(hass)
    assert len(goggles.starts) == 1 and not goggles.running
    await remove(hass, entry)


async def test_asleep_sends_nothing(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    goggles.fall_asleep()
    await later(hass, clock, 60)
    before = len(goggles.received)
    with pytest.raises(HomeAssistantError, match="asleep"):
        await turn_on(hass)
    with pytest.raises(HomeAssistantError, match="asleep"):
        await turn_off(hass)
    assert goggles.received[before:] == [] and goggles.connects == 1
    await remove(hass, entry)


async def test_a_stop_they_never_got_is_an_error(
    hass: HomeAssistant, goggles, quick_timeouts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(coordinator_module, "STOP_SETTLE_SECONDS", 0, raising=False)
    entry = await add_goggles(hass)
    session = entity_id(hass, "switch", "session")
    await call(hass, "switch", "turn_on", session)
    goggles.missed.add(0x02)
    with pytest.raises(HomeAssistantError, match="didn't confirm"):
        await call(hass, "switch", "turn_off", session)
    assert goggles.running and value(hass, "switch", "session") == STATE_ON
    goggles.missed.clear()
    await call(hass, "switch", "turn_off", session)
    assert not goggles.running and value(hass, "switch", "session") == STATE_OFF
    await remove(hass, entry)


async def test_a_stop_goes_by_the_status_when_its_answer_is_lost(hass: HomeAssistant, goggles, quick_timeouts) -> None:
    entry = await add_goggles(hass)
    session = entity_id(hass, "switch", "session")
    await call(hass, "switch", "turn_on", session)
    goggles.drop_next.add(0x02)
    await call(hass, "switch", "turn_off", session)
    assert not goggles.running and value(hass, "switch", "session") == STATE_OFF
    await remove(hass, entry)


async def test_no_start_when_the_session_write_goes_unanswered(hass: HomeAssistant, goggles, quick_timeouts) -> None:
    entry = await add_goggles(hass)
    goggles.silent.add(0x08)
    with pytest.raises(HomeAssistantError, match="no reply"):
        await turn_on(hass)
    assert goggles.stores_written() == 1 and goggles.starts == []
    await remove(hass, entry)


async def test_no_start_when_the_link_drops_after_the_session_write(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    real = goggles.written

    def written(raw: bytes) -> None:
        real(raw)
        if raw[2] == 0x08:
            goggles.drop_link()
    goggles.written = written
    with pytest.raises(HomeAssistantError):
        await turn_on(hass)
    assert goggles.starts == []
    # Nothing sends it later either, once the link is back.
    goggles.written = real
    await later(hass, clock, 31)
    coordinator(hass).check_presence()
    await settle(hass)
    assert goggles.connected and goggles.starts == []
    await remove(hass, entry)


async def test_reconnects_for_a_start_that_is_asked_for(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    goggles.drop_link()
    await settle(hass)
    await turn_on(hass)
    assert goggles.connects == 2 and len(goggles.starts) == 1 and goggles.running
    await remove(hass, entry)


# ---- the power button ----


async def press(hass: HomeAssistant, goggles, clock, presses: int = 1) -> None:
    goggles.press_power(presses)
    await settle(hass)
    await later(hass, clock, BUTTON_SETTLE_SECONDS + 0.1)
    goggles.clicks_expire()
    await settle(hass)


async def test_one_press_starts_then_stops(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    await press(hass, goggles, clock)
    assert len(goggles.starts) == 1 and goggles.running
    event = state(hass, "event", "power_button")
    assert event.attributes["event_type"] == "single_press" and event.attributes["presses"] == 1
    await press(hass, goggles, clock)
    assert len(goggles.stops) == 1 and not goggles.running
    assert len(goggles.starts) == 1
    await remove(hass, entry)


async def test_two_presses_stop_and_let_go(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    await turn_on(hass)
    await press(hass, goggles, clock, 2)
    assert state(hass, "event", "power_button").attributes["event_type"] == "double_press"
    assert not goggles.running and not goggles.connected
    assert len(goggles.starts) == 1
    await remove(hass, entry)


async def test_press_with_the_button_switch_off_only_fires_the_event(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "power_button_session"))
    await press(hass, goggles, clock)
    assert state(hass, "event", "power_button").attributes["event_type"] == "single_press"
    assert goggles.starts == [] and goggles.stores_written() == 0
    await remove(hass, entry)


async def test_a_repeated_status_is_not_another_press(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    goggles.press_power(1)
    goggles.push_status()  # the same count again, as a status read would bring it
    await settle(hass)
    await later(hass, clock, BUTTON_SETTLE_SECONDS + 0.1)
    await later(hass, clock, 31)  # a poll reads the same count once more
    assert len(goggles.starts) == 1
    await remove(hass, entry)
