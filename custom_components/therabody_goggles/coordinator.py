"""Polling coordinator for SmartGoggles."""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Callable
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import protocol as P
from .const import (BUTTON_SETTLE_SECONDS, CUSTOM_CHAMBERS, CUSTOM_MOTORS, LET_GO_SECONDS, DEFAULT_SETTINGS, DOMAIN, DURATION_MAX, HEAT_LEVELS, IDLE_DISCONNECT_SECONDS, IDLE_INTERVAL, MONITOR_CHECK_INTERVAL,
                    MONITOR_COOLDOWN_MAX_SECONDS, MONITOR_COOLDOWN_SECONDS, MONITOR_KEY, MONITOR_KICK_SECONDS,
                    MONITOR_NO_PULSE_SECONDS, MONITOR_RETRY_SECONDS, MODES, POWER_BUTTON_KEY, PRESENCE_FRESH_SECONDS, RUNNING_INTERVAL,
                    STOP_SETTLE_SECONDS, VIBRATION_LEVELS, WORN_HOLD_SECONDS)
from .device import GogglesClient, GogglesError

_LOGGER = logging.getLogger(__name__)


class GogglesCoordinator(DataUpdateCoordinator[P.Status]):
    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=IDLE_INTERVAL)
        self.address: str = entry.unique_id
        self.client = GogglesClient(entry.title, self._pushed_status, self._pushed_heart_rate, self._link_lost)
        self.heart_rate: int | None = None
        self.hrv: int | None = None
        self.settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.last_mode: str | None = None
        self._idle_cancel: CALLBACK_TYPE | None = None
        # Heart-rate monitor: stream while they're awake, off the charger and finding a pulse (i.e. worn).
        self.monitor_active = False
        self._monitor_since = 0.0
        self._last_pulse = 0.0
        self._monitor_next_try = 0.0  # monotonic; adverts don't trigger a connect before this
        self._monitor_releases = 0  # times in a row let go with no pulse
        self._last_kick = 0.0
        self.polled_asleep = False  # the last poll found them asleep and kept the last-known status
        self._may_run_until = 0.0  # monotonic; when the session last heard running is over at the latest
        self._last_flags: tuple | None = None
        self._last_clicks: int | None = None  # None until a link's first status says where the count stands
        self._pending_clicks = 0
        self._clicks_cancel: CALLBACK_TYPE | None = None
        self._let_go_until = 0.0  # monotonic; after a double press nothing connects before this unless asked to
        self._links_lost = 0  # counts dropped links, so a press heard on one link isn't acted on over the next
        self._button_listeners: list[Callable[[int], None]] = []

    @callback
    def _pushed_status(self, status: P.Status) -> None:
        """Every status frame, asked for or pushed (the goggles push one on each change, a button press included)."""
        self._retime(status)
        if status.running:
            self._may_run_until = time.monotonic() + DURATION_MAX * 60 - status.elapsed
        self._follow_goggles(status)
        self._track_clicks(status.clicks)
        self.async_set_updated_data(status)

    def _track_clicks(self, clicks: int) -> None:
        """The goggles hold a press count (1, 2...) in their status for ~2 s, then go back to 0. A press is a rise to a
        new count; wait a moment after the last rise so a double press reads as one double, not a single then a double."""
        prev, self._last_clicks = self._last_clicks, clicks
        if prev is None:
            # A link's first status: a count already there was pressed before Home Assistant was listening (the
            # press that woke them, perhaps), so it is where the count stands, not a press to act on.
            return
        if not clicks or clicks <= prev:
            return
        self._pending_clicks = clicks
        if self._clicks_cancel:
            self._clicks_cancel()
        link = self._links_lost

        @callback
        def _settled(_now) -> None:
            self._clicks_cancel = None
            # If the link dropped since the press, the button acts on the goggles again and nobody is looking at
            # Home Assistant: tell automations, but start or stop nothing over a new link.
            self._power_button(self._pending_clicks, act=link == self._links_lost)
        self._clicks_cancel = async_call_later(self.hass, BUTTON_SETTLE_SECONDS, _settled)

    def _follow_goggles(self, status: P.Status) -> None:
        """While a session runs, keep the session selects on what the goggles are doing, so a press of their heat or
        vibration button shows in Home Assistant and carries into the next session started from here."""
        if not status.running:
            return
        seen = {"mode": status.mode if 1 <= status.preset_raw <= 3 else None, "heat": P.heat_level(status, HEAT_LEVELS),
                "vibration": P.vibration_level(status, VIBRATION_LEVELS)}
        changed = False
        for key, value in seen.items():
            valid = value in MODES if key == "mode" else value != "unknown"
            if valid and self.settings.get(key) != value:
                self.settings[key] = value
                changed = True
        if changed:
            _LOGGER.debug("%s: settings follow the goggles: %s", self.name, seen)

    def add_button_listener(self, cb: Callable[[int], None]) -> Callable[[], None]:
        self._button_listeners.append(cb)
        return lambda: self._button_listeners.remove(cb)

    @callback
    def _power_button(self, clicks: int, act: bool = True) -> None:
        _LOGGER.debug("%s: power button x%s%s", self.name, clicks, "" if act else ", link lost since: not acted on")
        for cb in list(self._button_listeners):
            cb(clicks)
        if not act or not self.settings.get(POWER_BUTTON_KEY, True):
            return
        if clicks == 1:
            self.config_entry.async_create_background_task(self.hass, self._toggle_session(), "goggles power button")
        elif clicks == 2:
            self.config_entry.async_create_background_task(self.hass, self.async_let_go(), "goggles power button")

    async def async_let_go(self) -> None:
        """Stop any session and drop the link for a while. While Home Assistant holds the link, the power button only
        reports presses; once it lets go, the button switches the goggles off again, and they sleep by themselves about
        3 minutes after the link drops if left alone."""
        if self.data is not None and self.data.running:
            try:
                await self.async_stop_session()
            except HomeAssistantError as err:
                _LOGGER.warning("%s: power button: %s", self.name, err)
        self.monitor_active = False
        self._monitor_next_try = self._let_go_until = time.monotonic() + LET_GO_SECONDS
        async with self.client.lock:
            await self.client.disconnect()
        self._clear_heart_rate()
        _LOGGER.debug("%s: letting go for %ss (double press)", self.name, LET_GO_SECONDS)
        self.async_update_listeners()

    async def _toggle_session(self) -> None:
        try:
            if self.data is not None and self.data.running:
                await self.async_stop_session()
            else:
                await self.async_start_session()
        except HomeAssistantError as err:
            _LOGGER.warning("%s: power button: %s", self.name, err)

    @callback
    def _pushed_heart_rate(self, heart_rate: int | None, hrv: int | None) -> None:
        # Frames come every ~1.2 s: tell the entities without resetting the poll timer.
        self.heart_rate = heart_rate
        if heart_rate is not None:
            self._last_pulse = time.monotonic()
            self._monitor_releases = 0
        if hrv is not None or heart_rate is None:
            self.hrv = hrv
        self.async_update_listeners()

    def _clear_heart_rate(self) -> None:
        self.heart_rate = self.hrv = None

    @callback
    def _link_lost(self) -> None:
        """The Bluetooth link dropped (or we dropped it)."""
        self._links_lost += 1
        self._last_clicks = None
        was_monitoring, self.monitor_active = self.monitor_active, False
        if was_monitoring:
            self._monitor_next_try = 0.0  # a dropped link isn't a reason to wait: reconnect on the next advert
        self._clear_heart_rate()
        if self.data is not None:
            self._retime(self.data)
        self.async_update_listeners()

    @property
    def monitor_enabled(self) -> bool:
        return bool(self.settings.get(MONITOR_KEY, True))

    def _update_monitor(self, status: P.Status) -> None:
        """Start or end monitoring from a fresh status read. Caller holds the client lock."""
        now = time.monotonic()
        if self.monitor_active:
            if status.running:
                return
            if not self.monitor_enabled or status.charging:
                self.monitor_active = False
                self._monitor_next_try = now + (IDLE_INTERVAL.total_seconds() if status.charging else 0)
            elif now - max(self._last_pulse, self._monitor_since) > MONITOR_NO_PULSE_SECONDS:
                cooldown = min(MONITOR_COOLDOWN_SECONDS * 2 ** self._monitor_releases, MONITOR_COOLDOWN_MAX_SECONDS)
                self._monitor_releases += 1
                self.monitor_active = False
                self._monitor_next_try = now + cooldown
                _LOGGER.debug("%s: no pulse for %ss, letting go for %ss", self.name, MONITOR_NO_PULSE_SECONDS, cooldown)
            return
        if not self.monitor_enabled:
            return
        if status.charging:
            self._monitor_next_try = now + IDLE_INTERVAL.total_seconds()  # the next idle poll looks again
        elif now >= self._monitor_next_try or status.running:
            self.monitor_active = True
            self._monitor_since = now
            _LOGGER.debug("%s: heart-rate monitor on", self.name)

    async def async_set_monitor(self, on: bool) -> None:
        self.settings[MONITOR_KEY] = on
        if on:
            self._monitor_next_try = 0.0
            self._monitor_releases = 0
        self.async_update_listeners()
        if self.client.connected:
            await self.async_request_refresh()

    async def _sync_heart_rate_stream(self, status: P.Status) -> None:
        """Stream heart rate while a session runs or the monitor is on; stop it otherwise. Caller holds the client lock."""
        want = status.running or self.monitor_active
        try:
            if want and not self.client.heart_rate_streaming:
                await self.client.set_heart_rate_stream(True)
            elif not want and self.client.heart_rate_streaming:
                await self.client.set_heart_rate_stream(False)
        except GogglesError as err:
            _LOGGER.debug("%s heart-rate stream change failed: %s", self.name, err)
        if not want:
            self._clear_heart_rate()

    def _retime(self, status: P.Status) -> None:
        self.update_interval = (RUNNING_INTERVAL if status.running
                                else MONITOR_CHECK_INTERVAL if self.monitor_active else IDLE_INTERVAL)

    def _ble_device(self):
        dev = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if dev is None:
            raise GogglesError("goggles are not in range of a connectable Bluetooth adapter or proxy")
        return dev

    def _advert_fresh(self) -> bool:
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        return info is not None and time.monotonic() - info.time < PRESENCE_FRESH_SECONDS

    @property
    def awake(self) -> bool:
        """Connected, or advertising. Asleep they stop advertising and nothing can reach them."""
        return self.client.connected or self._advert_fresh()

    @property
    def worn(self) -> bool | None:
        """A pulse in the last WORN_HOLD_SECONDS while streaming. Unknown when nothing is listening for one."""
        if self.client.heart_rate_streaming:
            return time.monotonic() - self._last_pulse < WORN_HOLD_SECONDS
        if not self.monitor_enabled or self.monitor_active or not self.last_update_success:
            return None  # switched off, or it should be listening and isn't
        return False

    @callback
    def async_update_listeners(self) -> None:
        # Remember what the entities were last shown, so check_presence knows when Awake or Worn has changed since.
        self._last_flags = (self.awake, self.worn)
        super().async_update_listeners()

    @callback
    def check_presence(self, _now=None) -> None:
        """Every few seconds: refresh Awake and Worn, and act on the last advert heard, since HA's callback skips
        repeats of an unchanged advertisement, so the end of a wait or a
        wake-up can go unseen."""
        if (self.awake, self.worn) != self._last_flags:
            self.async_update_listeners()
        if not self.client.connected and self._advert_fresh():
            self.advertisement_seen()

    @callback
    def advertisement_seen(self) -> None:
        """Connect when the goggles advertise: after a failed poll, or to start the heart-rate monitor."""
        if self.client.connected or self.client.lock.locked():
            return  # locked means a read is already under way, and a second would only queue behind it
        now = time.monotonic()
        if now < self._monitor_next_try or now - self._last_kick < MONITOR_KICK_SECONDS:
            return
        if not self.last_update_success or self.polled_asleep or (self.monitor_enabled and not self.monitor_active):
            self._last_kick = now
            self.hass.async_create_task(self.async_request_refresh())

    def _schedule_idle_disconnect(self) -> None:
        if self._idle_cancel:
            self._idle_cancel()
            self._idle_cancel = None
        if self.monitor_active or (self.data is not None and self.data.running):
            return

        async def _drop(_now) -> None:
            self._idle_cancel = None
            if not self.monitor_active and (self.data is None or not self.data.running):
                async with self.client.lock:
                    await self.client.disconnect()
                self._clear_heart_rate()
                self.async_update_listeners()
        self._idle_cancel = async_call_later(self.hass, IDLE_DISCONNECT_SECONDS, _drop)

    def _asleep_status(self) -> P.Status | None:
        """What to show while they sleep: the last battery reading, and nothing running (asleep means off)."""
        if self.data is None:
            return None
        return dataclasses.replace(self.data, charging=False, motors_on=0, heat_on=False, elapsed=0,
                                   chamber_raw=0, preset_raw=0)

    def _require_awake(self) -> None:
        if not self.awake:
            raise HomeAssistantError("The goggles are asleep. Press their power button, then try again.")

    async def _async_update_data(self) -> P.Status:
        if not self.awake and self.data is not None and self.data.running and time.monotonic() < self._may_run_until:
            # Silence isn't sleep in the middle of a session: out of range, they may still be heating. So it's a failed
            # read, not off, until the longest session there is would be over.
            self.monitor_active = False
            self.update_interval = MONITOR_CHECK_INTERVAL
            self._clear_heart_rate()
            raise UpdateFailed("a session was running when they were last heard, and they haven't been heard since")
        if not self.awake:
            # Not an error: they sleep most of the day. Keep the entities available with the last-known battery.
            self.polled_asleep = True
            self.monitor_active = False
            self.update_interval = IDLE_INTERVAL
            self._clear_heart_rate()
            return self._asleep_status()
        self.polled_asleep = False
        if not self.client.connected and time.monotonic() < self._let_go_until:
            # Let go by a double press: a poll that connected would own the power button again, and the press meant
            # to switch them off would start a session. Keep showing what was last read.
            self.update_interval = IDLE_INTERVAL
            return self.data
        try:
            async with self.client.lock:
                await self.client.ensure(self._ble_device())
                status = await self.client.read_status()
                self._update_monitor(status)
                await self._sync_heart_rate_stream(status)
        except (GogglesError, Exception) as err:  # noqa: BLE001
            self.monitor_active = False
            self._monitor_next_try = time.monotonic() + MONITOR_RETRY_SECONDS
            self.update_interval = IDLE_INTERVAL
            self._clear_heart_rate()
            raise UpdateFailed(str(err) or err.__class__.__name__) from err
        self._retime(status)
        self.data = status
        self._schedule_idle_disconnect()
        return status

    async def async_start_session(self, mode: str | None = None, heat: str | None = None,
                                  vibration: str | None = None, duration: int | None = None, *,
                                  air_chambers: list[int] | None = None, chamber_order: str | None = None,
                                  inflate_seconds: int | None = None, hold_seconds: int | None = None,
                                  release_seconds: int | None = None, vibration_motors: list[int] | None = None) -> None:
        self._require_awake()
        self._let_go_until = 0.0  # asked for: the wait after a double press is over
        s = self.settings
        mode, heat, vibration = mode or s["mode"], heat or s["heat"], vibration or s["vibration"]
        duration = int(duration or s["duration"])
        if mode == "custom":
            air_chambers = air_chambers or [i + 1 for i, k in enumerate(CUSTOM_CHAMBERS) if s[k]]
            vibration_motors = vibration_motors or [i + 1 for i, k in enumerate(CUSTOM_MOTORS) if s[k]]
            chamber_order = chamber_order or s["custom_order"]
            inflate_seconds = inflate_seconds or s["custom_inflate"]
            hold_seconds = hold_seconds or s["custom_hold"]
            release_seconds = release_seconds or s["custom_release"]
            if not air_chambers:
                raise HomeAssistantError("The custom routine has no air chamber switched on")
            if not vibration_motors:
                vibration = "off"
        try:
            async with self.client.lock:
                await self.client.ensure(self._ble_device())
                # Read first, under the same lock as the writes: a session already running (started here, by their
                # own button, or by a second caller a moment ago) is not sent again.
                if (await self.client.read_status()).running:
                    raise HomeAssistantError("A session is already running. Stop it first.")
                ok = await self.client.request(P.T_SET_PRESET, P.session_payload(
                    mode, HEAT_LEVELS[heat], VIBRATION_LEVELS[vibration], duration, chambers=air_chambers,
                    order=chamber_order, inflate=inflate_seconds, hold=hold_seconds, release=release_seconds,
                    motors=vibration_motors))
                if not ok or ok[0] != 1:
                    raise HomeAssistantError("The goggles refused the session settings")
                ok = await self.client.request(P.T_CONTROL, P.control_preset(mode, True))
                if not ok or ok[0] != 1:
                    charging = self.client.status is not None and self.client.status.charging
                    raise HomeAssistantError(
                        "The goggles refused to start: they are charging. Unplug them first." if charging
                        else "The goggles refused to start")
                self.last_mode = mode
        except GogglesError as err:
            # The start may have reached the goggles with its answer lost: read again, so the switch shows what runs.
            await self.async_refresh()
            raise HomeAssistantError(str(err)) from err
        await self.async_refresh()

    async def async_stop_session(self) -> None:
        self._require_awake()
        mode = self.last_mode
        if self.data is not None and self.data.mode in P.MODE_TABLE:
            mode = self.data.mode
        try:
            async with self.client.lock:
                await self.client.ensure(self._ble_device())
                for m in ([mode] if mode else list(P.MODE_TABLE)):
                    await self.client.request(P.T_CONTROL, P.control_preset(m, False), required=False)
        except GogglesError as err:
            raise HomeAssistantError(str(err)) from err
        # A stop whose answer never comes raises nothing above, so go by what they say after it.
        await self.async_refresh()
        if self.last_update_success and self.data is not None and self.data.running:
            await asyncio.sleep(STOP_SETTLE_SECONDS)
            await self.async_refresh()
        if not self.last_update_success or (self.data is not None and self.data.running):
            raise HomeAssistantError("The goggles didn't confirm that the session stopped. Try again, or take them off.")

    async def async_shutdown(self) -> None:
        if self._clicks_cancel:
            self._clicks_cancel()
            self._clicks_cancel = None
        if self._idle_cancel:
            self._idle_cancel()
        await super().async_shutdown()
        await self.client.disconnect()
