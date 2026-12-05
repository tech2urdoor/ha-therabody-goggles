"""Fixtures for the tests that run inside a real Home Assistant, against the pretend goggles in fake_goggles.py.

They need `pytest-homeassistant-custom-component`, which brings Home Assistant with it. Nothing here touches a radio:
Home Assistant's Bluetooth stack runs with no adapter, and the integration's connect is pointed at the pretend goggles.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from fake_goggles import ADDRESS, FakeGoggles, service_info  # noqa: E402


@pytest.fixture(autouse=True)
def _custom_integrations(request: pytest.FixtureRequest) -> None:
    """Let Home Assistant load this integration, with its Bluetooth stack. Skipped for tests that don't use it."""
    if "hass" in request.fixturenames:
        request.getfixturevalue("enable_custom_integrations")
        request.getfixturevalue("enable_bluetooth")


class Clock:
    """The coordinator's monotonic clock, moved by the tests so waits of minutes cost nothing."""

    def __init__(self) -> None:
        self.now = 10_000.0

    def monotonic(self) -> float:
        return self.now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def goggles(clock: Clock):
    """The pretend goggles, awake and in range, with the integration's Bluetooth calls pointed at them."""
    from custom_components.therabody_goggles import coordinator as coordinator_module
    from custom_components.therabody_goggles import device as device_module

    fake = FakeGoggles()
    heard = {"at": None}

    async def establish_connection(client_class, ble_device, name, disconnected_callback=None, **kwargs):
        assert ble_device.address == ADDRESS
        return await fake.connect(disconnected_callback)

    def ble_device_from_address(hass, address, connectable=True):
        if address != ADDRESS or not fake.in_range:
            return None
        return SimpleNamespace(address=address, name="SmartGoggles")

    def last_service_info(hass, address, connectable=True):
        # Awake goggles advertise about ten times a second, so the last advert is always just now.
        if address != ADDRESS:
            return None
        if fake.awake and fake.in_range:
            heard["at"] = clock.now
        return None if heard["at"] is None else service_info(when=heard["at"])

    with (
        patch.object(device_module, "establish_connection", establish_connection),
        patch.object(coordinator_module.bluetooth, "async_ble_device_from_address", ble_device_from_address),
        patch.object(coordinator_module.bluetooth, "async_last_service_info", last_service_info),
        patch.object(coordinator_module, "time", SimpleNamespace(monotonic=clock.monotonic)),
    ):
        yield fake


@pytest.fixture
def quick_timeouts():
    """An answer that never comes is given up on in 50 ms rather than the integration's 5 s."""
    import asyncio

    from custom_components.therabody_goggles import device as device_module

    real_wait_for = asyncio.wait_for

    async def wait_for(fut, timeout):
        return await real_wait_for(fut, min(timeout, 0.05))

    fake = SimpleNamespace(wait_for=wait_for, get_running_loop=asyncio.get_running_loop, Lock=asyncio.Lock,
                           Future=asyncio.Future)
    with patch.object(device_module, "asyncio", fake):
        yield
