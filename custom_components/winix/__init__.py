"""Home Assistant setup for the hardened Winix fork."""

from collections.abc import Mapping

import aiohttp
from awesomeversion import AwesomeVersion
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_USERNAME, Platform, __version__
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import aiohttp_client

from .const import (
    FAN_SERVICES,
    REFRESH_TOKEN,
    WINIX_AUTH_RESPONSE,
    WINIX_DOMAIN,
    __min_ha_version__,
)
from .helpers import Helpers, WinixException
from .manager import WinixManager

type WinixConfigEntry = ConfigEntry[WinixManager]

SUPPORTED_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.FAN,
    Platform.HUMIDIFIER,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SELECT,
    Platform.SWITCH,
]


def _entry_data(data: Mapping) -> dict[str, str]:
    """Allowlist fields. Never merge old config or a form submission into storage."""
    legacy = data.get(WINIX_AUTH_RESPONSE)
    token = data.get(REFRESH_TOKEN)
    if not token:
        token = (
            legacy.get(REFRESH_TOKEN)
            if isinstance(legacy, Mapping)
            else getattr(legacy, REFRESH_TOKEN, None)
        )
    username = data.get(CONF_USERNAME)
    return {
        k: v
        for k, v in ((CONF_USERNAME, username), (REFRESH_TOKEN, token))
        if isinstance(v, str) and v
    }


async def async_migrate_entry(hass: HomeAssistant, entry: WinixConfigEntry) -> bool:
    """Drop v1 passwords, user identifiers and short-lived tokens before setup."""
    if entry.version == 1:
        hass.config_entries.async_update_entry(
            entry, data=_entry_data(entry.data), version=2
        )
    return entry.version == 2


async def async_setup_entry(hass: HomeAssistant, entry: WinixConfigEntry) -> bool:
    """Only a UI flow may accept a password. Setup never performs a password login."""
    if AwesomeVersion(__version__) < AwesomeVersion(__min_ha_version__):
        return False

    data = _entry_data(entry.data)
    if data != entry.data:
        hass.config_entries.async_update_entry(entry, data=data)
    if CONF_USERNAME not in data or REFRESH_TOKEN not in data:
        raise ConfigEntryAuthFailed("Sign in to Winix again")

    client = aiohttp_client.async_get_clientsession(hass)
    manager = WinixManager(hass, entry, 30, client)
    try:
        tokens = await Helpers.refresh(client, data[REFRESH_TOKEN])
        rotated = tokens.get("RefreshToken")
        if isinstance(rotated, str) and rotated and rotated != data[REFRESH_TOKEN]:
            hass.config_entries.async_update_entry(
                entry, data={**data, REFRESH_TOKEN: rotated}
            )
        session = await Helpers.open_session(client, data[CONF_USERNAME], tokens)
        await manager.prepare_devices_wrappers(session)
    except WinixException as err:
        if err.result_code:
            raise ConfigEntryAuthFailed("Sign in to Winix again") from None
        raise ConfigEntryNotReady("Unable to contact Winix") from None
    except (aiohttp.ClientError, TimeoutError):
        raise ConfigEntryNotReady("Unable to contact Winix") from None

    await manager.async_config_entry_first_refresh()
    manager.update_features()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, SUPPORTED_PLATFORMS)
    # A partial device list or an unavailable entity never authorizes registry deletion.
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload platforms and remove services only after the final successful unload."""
    if not await hass.config_entries.async_unload_platforms(entry, SUPPORTED_PLATFORMS):
        return False
    if not any(
        other.entry_id != entry.entry_id
        for other in hass.config_entries.async_loaded_entries(WINIX_DOMAIN)
    ):
        for service in FAN_SERVICES:
            hass.services.async_remove(WINIX_DOMAIN, service)
    return True
