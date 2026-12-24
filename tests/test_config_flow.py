"""Adding the goggles: found by Bluetooth discovery, or picked from goggles heard now."""
from __future__ import annotations

import inspect
from unittest.mock import patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from fake_goggles import ADDRESS
from helpers import TITLE
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.therabody_goggles import config_flow
from custom_components.therabody_goggles.const import DOMAIN

OTHER = "AA:BB:CC:DD:56:78"
# The bleak that came with older Home Assistants wants the signal strength here too.
OLDER_BLEAK = {"rssi": -60} if "rssi" in inspect.signature(BLEDevice).parameters else {}


def heard(address: str = ADDRESS, name: str = "SmartGoggles") -> BluetoothServiceInfoBleak:
    adv = AdvertisementData(local_name=name, manufacturer_data={}, service_data={}, service_uuids=[], tx_power=None,
                            rssi=-60, platform_data=())
    return BluetoothServiceInfoBleak(name=name, address=address, rssi=-60, manufacturer_data={}, service_data={},
                                     service_uuids=[], source="local", device=BLEDevice(address, name, None, **OLDER_BLEAK),
                                     advertisement=adv, connectable=True, time=0.0, tx_power=None)


def hearing(*infos):
    return patch.object(config_flow, "async_discovered_service_info", return_value=list(infos))


async def test_discovered_then_confirmed(hass: HomeAssistant, goggles) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=heard())
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"name": TITLE}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == TITLE
    assert result["data"] == {"address": ADDRESS}
    assert result["result"].unique_id == ADDRESS
    # Adding them reads them and no more: nothing is started.
    assert goggles.connects == 1
    assert goggles.starts == []


async def test_discovery_of_something_else_is_turned_away(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH},
                                                       data=heard(name="SomeOtherThing"))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_of_goggles_already_added(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=heard())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_picked_by_hand(hass: HomeAssistant, goggles) -> None:
    with hearing(heard(), heard(OTHER, "Speaker")):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    # Only goggles are offered.
    offered = result["data_schema"].schema["address"].container
    assert list(offered) == [ADDRESS]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == TITLE
    assert result["data"] == {"address": ADDRESS}


async def test_none_heard(hass: HomeAssistant) -> None:
    with hearing(heard(OTHER, "Speaker")):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_goggles_already_added_are_not_offered(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS}).add_to_hass(hass)
    with hearing(heard()):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_picked_while_a_discovery_waits(hass: HomeAssistant, goggles) -> None:
    """A discovery card already showing doesn't stop them being added by hand."""
    discovered = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=heard())
    assert discovered["type"] is FlowResultType.FORM
    with hearing(heard()):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Home Assistant takes the waiting card away once they're added.
    assert not [f for f in hass.config_entries.flow.async_progress() if f["flow_id"] == discovered["flow_id"]]
