"""Test component setup."""

import dataclasses
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.winix.const import WINIX_DOMAIN
from custom_components.winix.stub import MyWinixDeviceStub

from .common import config_entry, init_integration  # noqa: TID251

UPPERCASE_MAC = "847207352CE0"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_registry_is_preserved_for_uppercase_mac(
    hass: HomeAssistant,
    device_stub: MyWinixDeviceStub,
    device_data,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Existing registry entries are preserved when the API reports an uppercase MAC."""

    device_stub = dataclasses.replace(device_stub, mac=UPPERCASE_MAC)
    entity_registry = er.async_get(hass)

    # v1.x registered these with the lowercased MAC.
    unique_ids = [
        f"{SENSOR_DOMAIN}.{WINIX_DOMAIN}_{prefix}_{UPPERCASE_MAC.lower()}"
        for prefix in ("air_qvalue", "aqi")
    ]
    for unique_id in unique_ids:
        entity_registry.async_get_or_create(SENSOR_DOMAIN, WINIX_DOMAIN, unique_id)

    await init_integration(hass, device_stub, device_data, aioclient_mock)

    for unique_id in unique_ids:
        assert (
            entity_registry.async_get_entity_id(SENSOR_DOMAIN, WINIX_DOMAIN, unique_id)
            is not None
        )


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("error", [TimeoutError(), aiohttp.ClientError()])
async def test_setup_retries_on_network_error(
    hass: HomeAssistant, error: Exception
) -> None:
    """Temporary errors do not prompt for a password or retain old credentials."""
    entry = config_entry(hass)
    with patch("custom_components.winix.Helpers.refresh", side_effect=error):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.version == 2
    assert entry.data == {"username": "username", "refresh_token": "refresh_token"}
