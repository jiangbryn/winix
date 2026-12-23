"""Interactive login for the Winix integration."""

from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResult

from .const import REFRESH_TOKEN, WINIX_DOMAIN, WINIX_NAME
from .helpers import Helpers, WinixException

REAUTH_SCHEMA = probatio.Schema({probatio.Required(CONF_PASSWORD): str})
AUTH_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): str,
    }
)


class WinixFlowHandler(config_entries.ConfigFlow, domain=WINIX_DOMAIN):
    """Only persist an account name and a refresh token."""

    VERSION = 2

    async def _login(self, username: str, password: str, errors: dict) -> dict | None:
        try:
            token = await Helpers.async_login(self.hass, username, password)
        except WinixException as err:
            if err.result_code == "UserNotFoundException":
                errors["base"] = "invalid_user"
            else:
                errors["base"] = "invalid_auth" if err.result_code else "cannot_connect"
            return None
        if not isinstance(token, str) or not token:
            errors["base"] = "invalid_auth"
            return None
        return {CONF_USERNAME: username, REFRESH_TOKEN: token}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Validate credentials before creating an entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(username)
            self._abort_if_unique_id_configured()
            if data := await self._login(username, user_input[CONF_PASSWORD], errors):
                return self.async_create_entry(title=WINIX_NAME, data=data)
        return self.async_show_form(
            step_id="user", data_schema=AUTH_DATA_SCHEMA, errors=errors
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> FlowResult:
        """Reauthenticate the entry selected by HA."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> FlowResult:
        """Replace stored data completely on a successful login."""
        entry = self._get_reauth_entry()
        username = entry.data.get(CONF_USERNAME) or entry.unique_id
        if not username:
            return self.async_abort(reason="unknown")
        errors: dict[str, str] = {}
        if user_input is not None:
            if data := await self._login(username, user_input[CONF_PASSWORD], errors):
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            description_placeholders={CONF_USERNAME: username},
            data_schema=REAUTH_SCHEMA,
            errors=errors,
        )
