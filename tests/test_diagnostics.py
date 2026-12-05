"""The diagnostics download: useful for a bug report, with nothing in it that identifies the goggles or the wearer."""
from __future__ import annotations

import json

from fake_goggles import ADDRESS
from homeassistant.core import HomeAssistant

from custom_components.therabody_goggles.diagnostics import async_get_config_entry_diagnostics
from helpers import TITLE, add_goggles, remove, settle
from test_sessions import turn_on

HEART_RATE, RMSSD = 137, 211  # made up, and unlike any other number in the download


async def test_diagnostics_say_what_matters(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    await turn_on(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["firmware"] == "2.1.67"
    assert diag["status"]["preset_raw"] == 0x81 and diag["status"]["heat_temperature"] == 37
    assert diag["status"]["battery"] == 80
    assert diag["settings"]["mode"] == "smart_relax"
    assert diag["connected"] is True and diag["last_read_worked"] is True
    assert diag["read_every_seconds"] == 10
    json.dumps(diag)  # it has to be written out as JSON
    await remove(hass, entry)


async def test_diagnostics_leave_out_the_address_and_the_wearer(hass: HomeAssistant, goggles) -> None:
    entry = await add_goggles(hass)
    goggles.heart_rate(HEART_RATE, RMSSD)
    await settle(hass)
    assert entry.runtime_data.heart_rate == HEART_RATE  # the reading is there to leak
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    last_four = ADDRESS.replace(":", "")[-4:]
    for secret in (ADDRESS, ADDRESS.lower(), ADDRESS.replace(":", ""), last_four, last_four.lower(), TITLE,
                   entry.entry_id, str(HEART_RATE), str(RMSSD)):
        assert secret not in text, secret
    for key in ("heart_rate\"", "hrv", "worn", "address", "title"):
        assert key not in text, key
    await remove(hass, entry)


async def test_diagnostics_before_any_reading(hass: HomeAssistant, goggles) -> None:
    goggles.awake = False
    entry = await add_goggles(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["status"] is None and diag["firmware"] is None and diag["connected"] is False
    await remove(hass, entry)
