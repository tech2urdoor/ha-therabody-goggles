"""The integration set up in a real Home Assistant, talking to the pretend goggles in fake_goggles.py: setup and
unload, the coordinator's polls, a dropped link and its recovery, sleep, the heart-rate monitor, and every entity.

    bash tests/run.sh
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import parse_yaml
from pytest_homeassistant_custom_component.common import mock_restore_cache, mock_restore_cache_with_extra_data

from custom_components.therabody_goggles import coordinator as coordinator_module
from custom_components.therabody_goggles.device import GogglesClient, GogglesError
from custom_components.therabody_goggles.const import (DOMAIN, IDLE_DISCONNECT_SECONDS, IDLE_INTERVAL,
                                                        MONITOR_CHECK_INTERVAL, MONITOR_COOLDOWN_SECONDS,
                                                        MONITOR_NO_PULSE_SECONDS, RUNNING_INTERVAL, WORN_HOLD_SECONDS)
from fake_goggles import ADDRESS
from helpers import TITLE, add_goggles, call, entity_id, later, remove, settle, state, value

ENTITIES = {
    "binary_sensor": ["charging", "running", "heat", "vibration", "awake", "worn"],
    "event": ["power_button"],
    "number": ["session_duration", "custom_inflate", "custom_hold", "custom_release"],
    "select": ["session_mode", "session_heat", "session_vibration", "custom_order"],
    "sensor": ["battery", "mode", "elapsed", "heat_temperature", "heat_level", "vibration_level", "active_chamber",
               "error", "heart_rate", "hrv"],
    "switch": ["session", "heart_rate_monitor", "power_button_session", "custom_chamber_1", "custom_chamber_2",
               "custom_chamber_3", "custom_motor_1", "custom_motor_2", "custom_motor_3", "custom_motor_4"],
}
# Read from the goggles: unavailable when a read fails. The rest are settings kept in Home Assistant, or Awake and Worn.
FROM_GOGGLES = {("binary_sensor", k) for k in ("charging", "running", "heat", "vibration")} | {
    ("sensor", k) for k in ENTITIES["sensor"]} | {("switch", "session")}


def coordinator(hass: HomeAssistant):
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    return entry.runtime_data


# ---- setup and unload ----


async def test_every_entity_and_the_device(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert sorted(e.unique_id for e in registered) == sorted(
        f"{ADDRESS}_{k}" for keys in ENTITIES.values() for k in keys)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (device.manufacturer, device.model, device.name) == ("Therabody", "SmartGoggles", TITLE)
    assert device.sw_version == "2.1.67"
    assert (dr.CONNECTION_BLUETOOTH, ADDRESS) in device.connections
    await remove(hass, entry)


async def test_setup_reads_and_starts_nothing(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    sent = [t for t, _ in goggles.received]
    # Handshake, clock, product info, status, then the heart-rate stream for the monitor.
    assert sent == [0x01, 0x06, 0x20, 0x03, 0x21]
    assert goggles.received[0][1] == b"Goggles"
    assert goggles.starts == [] and goggles.stores_written() == 0
    await remove(hass, entry)


async def test_setup_while_asleep(hass: HomeAssistant, goggles) -> None:
    """They sleep most of the day. Setup doesn't wait for them and nothing tries to connect."""
    goggles.awake = False
    entry = await add_goggles(hass)
    assert goggles.connects == 0
    assert value(hass, "sensor", "battery") == STATE_UNKNOWN
    assert value(hass, "switch", "session") == STATE_UNKNOWN
    assert value(hass, "binary_sensor", "awake") == STATE_OFF
    assert value(hass, "select", "session_mode") == "smart_relax"
    # Woken: the next advert connects.
    goggles.awake = True
    coordinator(hass).advertisement_seen()
    await settle(hass)
    assert goggles.connects == 1
    assert value(hass, "sensor", "battery") == "80"
    await remove(hass, entry)


async def test_setup_when_connect_fails(hass: HomeAssistant, goggles) -> None:
    goggles.connect_failures = 1
    entry = await add_goggles(hass)
    for platform, key in FROM_GOGGLES:
        assert value(hass, platform, key) == STATE_UNAVAILABLE, (platform, key)
    # Settings stay usable while the goggles can't be reached.
    assert value(hass, "select", "session_heat") == "low"
    assert value(hass, "number", "session_duration") == "15"
    await remove(hass, entry)


async def test_unload_lets_go(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    assert goggles.connected
    await remove(hass, entry)
    assert not goggles.connected
    assert goggles.starts == [] and goggles.stops == []


async def test_restart_with_a_session_shown_running_starts_nothing(hass: HomeAssistant, goggles) -> None:
    """The session switch isn't restored: a restart never sends a start."""
    mock_restore_cache(hass, [State(entity_id_for("switch", "session"), STATE_ON)])
    entry = await add_goggles(hass)
    assert goggles.starts == []
    assert value(hass, "switch", "session") == STATE_OFF
    await remove(hass, entry)


def entity_id_for(platform: str, key: str) -> str:
    """The entity id Home Assistant will give an entity, for restore-cache states set before setup."""
    names = {"session": "session", "session_mode": "session_mode", "session_heat": "session_heat",
             "session_duration": "session_duration", "heart_rate_monitor": "heart_rate_monitor",
             "custom_chamber_2": "custom_air_over_the_eyes", "custom_inflate": "custom_inflate_time", "battery": "battery"}
    return f"{platform}.smartgoggles_1234_{names[key]}"


async def test_settings_come_back_after_a_restart(hass: HomeAssistant, goggles) -> None:
    # One call: each replaces the whole restore cache.
    mock_restore_cache_with_extra_data(hass, [
        (State(entity_id_for("select", "session_mode"), "focus"), {}),
        (State(entity_id_for("select", "session_heat"), "high"), {}),
        (State(entity_id_for("switch", "custom_chamber_2"), STATE_ON), {}),
        (State(entity_id_for("switch", "heart_rate_monitor"), STATE_OFF), {}),
        (State(entity_id_for("number", "session_duration"), "20"),
         {"native_value": 20, "native_unit_of_measurement": "min", "native_min_value": 1, "native_max_value": 30,
          "native_step": 1}),
        (State(entity_id_for("number", "custom_inflate"), "8"),
         {"native_value": 8, "native_unit_of_measurement": "s", "native_min_value": 2, "native_max_value": 10,
          "native_step": 1}),
        (State(entity_id_for("sensor", "battery"), "55"), {"native_value": 55, "native_unit_of_measurement": "%"}),
    ])
    goggles.awake = False
    entry = await add_goggles(hass)
    settings = coordinator(hass).settings
    assert (settings["mode"], settings["heat"], settings["duration"]) == ("focus", "high", 20)
    assert (settings["custom_chamber_2"], settings["custom_inflate"], settings["heart_rate_monitor"]) == (True, 8, False)
    # Asleep after a restart, the battery shows its last reading rather than unknown.
    assert value(hass, "sensor", "battery") == "55"
    await remove(hass, entry)


# ---- the coordinator ----


async def test_monitor_holds_the_link_and_polls_every_30_s(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    c = coordinator(hass)
    assert c.monitor_active and goggles.streaming
    assert c.update_interval == MONITOR_CHECK_INTERVAL
    reads = goggles.count(0x03)
    await later(hass, clock, MONITOR_CHECK_INTERVAL.total_seconds() + 1)
    assert goggles.count(0x03) == reads + 1
    assert goggles.connects == 1
    assert state(hass, "switch", "heart_rate_monitor").attributes["streaming"] is True
    await remove(hass, entry)


async def test_on_the_charger_polls_every_10_min_and_lets_go(hass: HomeAssistant, goggles, clock) -> None:
    goggles.charging = True
    entry = await add_goggles(hass)
    c = coordinator(hass)
    assert not c.monitor_active and not goggles.streaming
    assert c.update_interval == IDLE_INTERVAL
    assert value(hass, "binary_sensor", "charging") == STATE_ON
    await later(hass, clock, IDLE_DISCONNECT_SECONDS + 1)
    assert not goggles.connected
    assert value(hass, "binary_sensor", "awake") == STATE_ON  # still advertising
    reads = goggles.count(0x03)
    await later(hass, clock, IDLE_INTERVAL.total_seconds() + 1)
    assert goggles.count(0x03) == reads + 1
    assert goggles.connects == 2
    await remove(hass, entry)


async def test_an_advert_during_a_read_starts_no_second_one(hass: HomeAssistant, goggles, clock) -> None:
    """Both can come due together, and which goes first differs from one machine to the next."""
    goggles.charging = True
    entry = await add_goggles(hass)
    await later(hass, clock, IDLE_DISCONNECT_SECONDS + 1)
    clock.now += IDLE_INTERVAL.total_seconds()
    c = coordinator(hass)
    reads = goggles.count(0x03)
    read = hass.async_create_task(c.async_refresh())
    assert c.client.lock.locked() and not goggles.connected  # under way, not connected yet
    c.advertisement_seen()
    await read
    await settle(hass)
    assert goggles.count(0x03) == reads + 1
    await remove(hass, entry)


async def test_dropped_link_recovers_on_the_next_advert(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    goggles.drop_link()
    await settle(hass)
    c = coordinator(hass)
    assert not c.monitor_active
    # Last-known readings stay up; the link's loss isn't a failed read.
    assert value(hass, "sensor", "battery") == "80"
    await later(hass, clock, 5)
    c.check_presence()
    await settle(hass)
    assert goggles.connects == 2 and goggles.connected
    assert c.monitor_active
    await remove(hass, entry)


async def test_failed_read_marks_readings_unavailable_then_recovers(hass: HomeAssistant, goggles, clock) -> None:
    goggles.charging = True  # so the link is let go and the next poll has to connect
    entry = await add_goggles(hass)
    await later(hass, clock, IDLE_DISCONNECT_SECONDS + 1)
    goggles.connect_failures = 1
    await later(hass, clock, IDLE_INTERVAL.total_seconds() + 1)
    assert not coordinator(hass).last_update_success
    for platform, key in FROM_GOGGLES:
        assert value(hass, platform, key) == STATE_UNAVAILABLE, (platform, key)
    assert value(hass, "select", "session_mode") == "smart_relax"
    assert value(hass, "binary_sensor", "awake") == STATE_ON
    # The next advert after a failed read tries again.
    await later(hass, clock, 31)
    coordinator(hass).check_presence()
    await settle(hass)
    assert coordinator(hass).last_update_success
    assert value(hass, "sensor", "battery") == "80"
    await remove(hass, entry)


async def test_status_without_an_answer_is_a_failed_read(hass: HomeAssistant, goggles, clock, quick_timeouts) -> None:
    goggles.charging = True
    entry = await add_goggles(hass)
    goggles.silent.add(0x03)
    await later(hass, clock, IDLE_INTERVAL.total_seconds() + 1)
    assert not coordinator(hass).last_update_success
    assert value(hass, "sensor", "battery") == STATE_UNAVAILABLE
    await remove(hass, entry)


async def test_asleep_keeps_the_last_battery_and_shows_off(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "session"))
    assert value(hass, "switch", "session") == STATE_ON
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "session"))
    goggles.fall_asleep()
    await settle(hass)
    await later(hass, clock, 60)
    c = coordinator(hass)
    assert c.polled_asleep and c.last_update_success
    assert value(hass, "sensor", "battery") == "80"
    assert value(hass, "switch", "session") == STATE_OFF
    assert value(hass, "binary_sensor", "running") == STATE_OFF
    assert value(hass, "sensor", "mode") == "off"
    assert value(hass, "binary_sensor", "awake") == STATE_OFF
    assert value(hass, "binary_sensor", "worn") == STATE_OFF
    assert value(hass, "sensor", "heart_rate") == STATE_UNKNOWN
    await remove(hass, entry)


async def test_lost_in_a_session_is_unavailable_not_off(hass: HomeAssistant, goggles, clock) -> None:
    """Silence isn't sleep while a session may still be running, heat and all: they could be out of range."""
    entry = await add_goggles(hass)
    c = coordinator(hass)
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "session"))
    goggles.in_range = False
    goggles.drop_link()
    await settle(hass)
    await later(hass, clock, 60)
    assert not c.last_update_success and not c.polled_asleep
    for platform, key in (("switch", "session"), ("binary_sensor", "running"), ("binary_sensor", "heat"),
                          ("sensor", "mode"), ("sensor", "heat_level")):
        assert value(hass, platform, key) == STATE_UNAVAILABLE, key
    assert value(hass, "binary_sensor", "awake") == STATE_OFF
    # Heard again, they're read again.
    goggles.in_range = True
    await later(hass, clock, 15)
    c.check_presence()
    await settle(hass)
    assert value(hass, "switch", "session") == STATE_ON
    # Not heard for longer than any session lasts, they're off whatever happened.
    goggles.in_range = False
    goggles.drop_link()
    await settle(hass)
    await later(hass, clock, 31 * 60)
    assert c.last_update_success and c.polled_asleep
    assert value(hass, "switch", "session") == STATE_OFF
    assert value(hass, "sensor", "battery") == "80"
    await remove(hass, entry)


async def test_worn_is_unknown_when_nothing_is_listening_for_a_pulse(hass: HomeAssistant, goggles, clock) -> None:
    async def fails(self, on: bool) -> None:
        raise GogglesError("write failed")

    with patch.object(GogglesClient, "set_heart_rate_stream", fails):
        entry = await add_goggles(hass)
        assert coordinator(hass).monitor_active and not goggles.streaming
        assert value(hass, "binary_sensor", "worn") == STATE_UNKNOWN
    goggles.connect_failures = 9
    goggles.drop_link()
    await settle(hass)
    await coordinator(hass).async_refresh()
    await settle(hass)
    assert value(hass, "binary_sensor", "awake") == STATE_ON, "advertising, but it can't connect"
    assert value(hass, "binary_sensor", "worn") == STATE_UNKNOWN
    await remove(hass, entry)


async def test_everything_shown_has_its_words(hass: HomeAssistant, goggles) -> None:
    """Home Assistant shows the bare key of anything the translations leave out."""
    entry = await add_goggles(hass)
    here = Path(coordinator_module.__file__).parent
    words = json.loads((here / "strings.json").read_text())
    assert words == json.loads((here / "translations" / "en.json").read_text())
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {(item.domain, item.translation_key) for item in entities} == {
        (platform, key) for platform, keys in words["entity"].items() for key in keys
    }
    for item in entities:
        mine = words["entity"][item.domain][item.translation_key]
        assert set((item.capabilities or {}).get("options", [])) == set(mine.get("state", {})), item.entity_id
    actions = parse_yaml((here / "services.yaml").read_text())
    assert {name: set(action.get("fields", {})) for name, action in actions.items()} == {
        name: set(action.get("fields", {})) for name, action in words["services"].items()}
    await remove(hass, entry)


async def test_monitor_lets_go_with_no_pulse_and_backs_off(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    c = coordinator(hass)
    await later(hass, clock, MONITOR_NO_PULSE_SECONDS + 1)
    assert not c.monitor_active
    await later(hass, clock, IDLE_DISCONNECT_SECONDS + 1)
    assert not goggles.connected
    # Adverts don't reconnect during the cooldown.
    await later(hass, clock, MONITOR_COOLDOWN_SECONDS / 2)
    c.check_presence()
    await settle(hass)
    assert not goggles.connected
    await later(hass, clock, MONITOR_COOLDOWN_SECONDS)
    c.check_presence()
    await settle(hass)
    assert goggles.connected and c.monitor_active
    await remove(hass, entry)


async def test_monitor_switched_off_stops_the_stream(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "heart_rate_monitor"))
    assert not goggles.streaming
    assert value(hass, "binary_sensor", "worn") == STATE_UNKNOWN
    await later(hass, clock, IDLE_DISCONNECT_SECONDS + 1)
    assert not goggles.connected
    await remove(hass, entry)


async def test_heart_rate_and_worn(hass: HomeAssistant, goggles, clock) -> None:
    entry = await add_goggles(hass)
    assert value(hass, "binary_sensor", "worn") == STATE_OFF
    goggles.heart_rate(0, 0)  # streaming, not worn yet
    await settle(hass)
    assert value(hass, "sensor", "heart_rate") == STATE_UNKNOWN
    goggles.heart_rate(64)
    await settle(hass)
    assert value(hass, "sensor", "heart_rate") == "64"
    assert value(hass, "sensor", "hrv") == STATE_UNKNOWN
    goggles.heart_rate(66, 31)
    await settle(hass)
    assert (value(hass, "sensor", "heart_rate"), value(hass, "sensor", "hrv")) == ("66", "31")
    hr = state(hass, "sensor", "heart_rate")
    assert hr.attributes["unit_of_measurement"] == "bpm" and hr.attributes["state_class"] == "measurement"
    assert state(hass, "sensor", "hrv").attributes["unit_of_measurement"] == "ms"
    await later(hass, clock, 1)
    coordinator(hass).check_presence()
    assert value(hass, "binary_sensor", "worn") == STATE_ON
    # A missed reading doesn't flap Worn; a long gap ends it.
    await later(hass, clock, WORN_HOLD_SECONDS + 1)
    coordinator(hass).check_presence()
    await settle(hass)
    assert value(hass, "binary_sensor", "worn") == STATE_OFF
    await remove(hass, entry)


# ---- entities during a session ----


async def test_entities_idle(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    expected = {
        ("binary_sensor", "charging"): STATE_OFF, ("binary_sensor", "running"): STATE_OFF,
        ("binary_sensor", "heat"): STATE_OFF, ("binary_sensor", "vibration"): STATE_OFF,
        ("binary_sensor", "awake"): STATE_ON, ("binary_sensor", "worn"): STATE_OFF,
        ("sensor", "battery"): "80", ("sensor", "mode"): "off", ("sensor", "elapsed"): "0",
        ("sensor", "heat_temperature"): "0", ("sensor", "heat_level"): "off", ("sensor", "vibration_level"): "off",
        ("sensor", "active_chamber"): "0", ("sensor", "error"): "none", ("sensor", "heart_rate"): STATE_UNKNOWN,
        ("sensor", "hrv"): STATE_UNKNOWN, ("switch", "session"): STATE_OFF, ("switch", "heart_rate_monitor"): STATE_ON,
        ("switch", "power_button_session"): STATE_ON, ("switch", "custom_chamber_1"): STATE_ON,
        ("switch", "custom_chamber_2"): STATE_OFF, ("switch", "custom_chamber_3"): STATE_OFF,
        ("switch", "custom_motor_1"): STATE_ON, ("select", "session_mode"): "smart_relax",
        ("select", "session_heat"): "low", ("select", "session_vibration"): "low", ("select", "custom_order"): "1-2-3",
        ("number", "session_duration"): "15", ("number", "custom_inflate"): "5", ("number", "custom_hold"): "5",
        ("number", "custom_release"): "5", ("event", "power_button"): STATE_UNKNOWN,
    }
    for (platform, key), want in expected.items():
        assert value(hass, platform, key) == want, (platform, key)
    battery = state(hass, "sensor", "battery").attributes
    assert battery["device_class"] == "battery" and battery["unit_of_measurement"] == "%"
    assert state(hass, "sensor", "mode").attributes["options"] == ["off", "smart_relax", "focus", "sleep", "unknown"]
    assert state(hass, "select", "session_vibration").attributes["options"] == ["off", "low", "high", "wave", "pulse"]
    assert state(hass, "select", "custom_order").attributes["options"][0] == "1-2-3"
    duration = state(hass, "number", "session_duration").attributes
    assert (duration["min"], duration["max"], duration["unit_of_measurement"]) == (1, 30, "min")
    assert state(hass, "event", "power_button").attributes["event_types"] == [
        "single_press", "double_press", "triple_press", "multi_press"]
    await remove(hass, entry)


async def test_entities_in_a_session(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await call(hass, "select", "select_option", entity_id(hass, "select", "session_heat"), option="medium")
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "session"))
    goggles.tick(7)
    await settle(hass)
    expected = {
        ("binary_sensor", "running"): STATE_ON, ("binary_sensor", "heat"): STATE_ON,
        ("binary_sensor", "vibration"): STATE_ON, ("sensor", "mode"): "smart_relax", ("sensor", "elapsed"): "7",
        ("sensor", "heat_temperature"): "40", ("sensor", "heat_level"): "medium", ("sensor", "vibration_level"): "low",
        ("sensor", "active_chamber"): "1", ("switch", "session"): STATE_ON,
    }
    for (platform, key), want in expected.items():
        assert value(hass, platform, key) == want, (platform, key)
    temp = state(hass, "sensor", "heat_temperature").attributes
    assert temp["unit_of_measurement"] == "°C" and temp["device_class"] == "temperature"
    # A session streams heart rate whatever the monitor switch says.
    assert goggles.streaming
    await remove(hass, entry)


async def test_a_button_started_session_and_its_buttons(hass: HomeAssistant, goggles) -> None:
    """Their own buttons act by themselves; the selects follow, so the next session from here starts the same way."""
    entry = await add_goggles(hass)
    goggles.button_session(2)
    await settle(hass)
    assert value(hass, "sensor", "mode") == "focus"
    assert value(hass, "select", "session_mode") == "focus"
    assert value(hass, "select", "session_heat") == "medium"
    goggles.press_heat()
    await settle(hass)
    assert value(hass, "sensor", "heat_level") == "high"
    assert value(hass, "select", "session_heat") == "high"
    goggles.press_heat()
    await settle(hass)
    assert value(hass, "sensor", "heat_level") == "off"
    assert value(hass, "binary_sensor", "heat") == "off"
    assert value(hass, "select", "session_heat") == "off"
    goggles.press_vibration()
    await settle(hass)
    assert value(hass, "select", "session_vibration") == "high"
    assert goggles.starts == []
    await remove(hass, entry)


async def test_session_ends_by_itself(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await call(hass, "number", "set_value", entity_id(hass, "number", "session_duration"), value=1)
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "session"))
    assert coordinator(hass).update_interval == RUNNING_INTERVAL
    goggles.tick(60)
    await settle(hass)
    assert value(hass, "switch", "session") == STATE_OFF
    assert coordinator(hass).update_interval == MONITOR_CHECK_INTERVAL
    assert len(goggles.starts) == 1
    await remove(hass, entry)


async def test_error_code(hass: HomeAssistant, goggles) -> None:
    goggles.error = 1
    entry = await add_goggles(hass)
    assert value(hass, "sensor", "error") == "heater_temperature"
    goggles.error = 9
    goggles.push_status()
    await settle(hass)
    assert value(hass, "sensor", "error") == "unknown"
    await remove(hass, entry)
