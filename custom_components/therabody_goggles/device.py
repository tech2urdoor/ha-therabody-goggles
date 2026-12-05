"""Bluetooth client for one pair of SmartGoggles."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.util import dt as dt_util

from . import protocol as P
from .const import NOTIFY_UUID, WRITE_UUID

_LOGGER = logging.getLogger(__name__)


class GogglesError(Exception):
    """A request failed or was refused."""


class GogglesClient:
    def __init__(self, name: str, on_status: Callable[[P.Status], None],
                 on_heart_rate: Callable[[int | None, int | None], None],
                 on_link_lost: Callable[[], None] | None = None) -> None:
        self._name = name
        self._on_status = on_status
        self._on_heart_rate = on_heart_rate
        self._on_link_lost = on_link_lost
        self.heart_rate_streaming = False
        self._client: BleakClientWithServiceCache | None = None
        self._waiters: dict[int, asyncio.Future[bytes]] = {}
        self.lock = asyncio.Lock()
        self.firmware: str | None = None
        self.status: P.Status | None = None

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def ensure(self, ble_device: BLEDevice) -> None:
        if self.connected:
            return
        try:
            client = await establish_connection(
                BleakClientWithServiceCache, ble_device, self._name,
                disconnected_callback=self._on_disconnect, max_attempts=3,
            )
        except (BleakError, TimeoutError, OSError) as err:
            raise GogglesError(f"could not connect: {err}") from err
        self._client = client
        self.heart_rate_streaming = False
        try:
            await client.start_notify(NOTIFY_UUID, self._on_notify)
            reply = await self.request(P.T_CONNECT, b"Goggles")
            if not reply or reply[0] != 1:
                raise GogglesError("goggles refused the connect handshake")
            await self.request(P.T_SET_RTC, P.rtc_payload(dt_util.now()), required=False)
            if self.firmware is None:
                info = await self.request(P.T_PRODUCT, [1], required=False)
                if info:
                    self.firmware = P.parse_firmware(info)
        except BleakError as err:
            await self.disconnect()
            raise GogglesError(f"connect failed: {err}") from err
        except Exception:
            await self.disconnect()
            raise

    async def request(self, ftype: int, data, timeout: float = 5.0, required: bool = True) -> bytes | None:
        if not self.connected:
            raise GogglesError("not connected")
        fut: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._waiters[ftype] = fut
        _LOGGER.debug("%s -> %s", self._name, P.frame(ftype, data).hex(" "))
        try:
            await self._client.write_gatt_char(WRITE_UUID, P.frame(ftype, data), response=False)
        except BleakError as err:
            self._waiters.pop(ftype, None)
            raise GogglesError(f"write failed: {err}") from err
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            if required:
                raise GogglesError(f"no reply to request type {ftype:#04x}") from None
            return None
        finally:
            self._waiters.pop(ftype, None)

    async def set_heart_rate_stream(self, on: bool) -> None:
        """Start or stop the PPG stream. Start has no short reply (the stream itself follows), so don't wait on it."""
        if not self.connected:
            raise GogglesError("not connected")
        if on:
            try:
                await self._client.write_gatt_char(WRITE_UUID, P.frame(P.T_HEART_RATE, [1]), response=False)
            except BleakError as err:
                raise GogglesError(f"write failed: {err}") from err
        else:
            await self.request(P.T_HEART_RATE, [0], required=False)
        self.heart_rate_streaming = on

    async def read_status(self) -> P.Status:
        payload = await self.request(P.T_STATUS, [1])
        status = P.parse_status(payload or b"")
        if status is None:
            raise GogglesError("short status frame")
        return status

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        self.heart_rate_streaming = False
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                _LOGGER.debug("%s disconnect failed", self._name, exc_info=True)

    def _on_disconnect(self, client) -> None:
        _LOGGER.debug("%s disconnected", self._name)
        if self._client is client or self._client is None:
            self._client = None
            self.heart_rate_streaming = False
            if self._on_link_lost is not None:
                self._on_link_lost()

    def _on_notify(self, _char, data: bytearray) -> None:
        raw = bytes(data)
        _LOGGER.debug("%s <- %s", self._name, raw.hex(" "))
        parsed = P.parse(raw)
        if parsed is None:
            return
        ftype, payload = parsed
        if ftype == P.T_HEART_RATE and len(payload) > 1:
            reading = P.parse_heart_rate(payload)
            if reading is not None:
                self._on_heart_rate(*reading)
            return
        if ftype == P.T_STATUS:
            status = P.parse_status(payload)
            if status is not None:
                self.status = status
                self._on_status(status)
        fut = self._waiters.get(ftype)
        if fut is not None and not fut.done():
            fut.set_result(payload)
