"""Security regressions using synthetic accounts and disconnected transports."""

import ast
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError

from custom_components.winix import async_migrate_entry, async_setup_entry
from custom_components.winix.const import WINIX_DOMAIN
from custom_components.winix.driver import AirPurifierDriver
from custom_components.winix.helpers import Helpers, WinixException

from .common import config_entry


def test_no_external_installer():
    component = Path(__file__).resolve().parents[1] / "custom_components/winix"
    assert json.loads((component / "manifest.json").read_text())["requirements"] == []
    imports = set()
    for path in component.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                imports.update(item.name.split(".")[0] for item in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                imports.add(node.module.split(".")[0])
    assert not imports.intersection(
        {
            "winix",
            "warrant",
            "warrant_lite",
            "jose",
            "ecdsa",
            "boto3",
            "botocore",
            "Crypto",
        }
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_reauth_replaces_previous_data(hass):
    entry = config_entry(hass)
    assert await async_migrate_entry(hass, entry)
    with (
        patch.object(Helpers, "async_login", return_value="new-refresh"),
        patch("custom_components.winix.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            WINIX_DOMAIN,
            context={
                "source": SOURCE_REAUTH,
                "entry_id": entry.entry_id,
                "unique_id": entry.unique_id,
            },
            data=entry.data,
        )
        assert result["step_id"] == "reauth_confirm"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "input-never-persisted"}
        )
        await hass.async_block_till_done()
        assert result["reason"] == "reauth_successful"
    assert entry.data == {"username": "username", "refresh_token": "new-refresh"}


@pytest.mark.parametrize("code", ["900", "400", "NotAuthorizedException"])
async def test_expired_session_never_replays_password(hass, code):
    entry = config_entry(hass)
    with (
        patch.object(Helpers, "refresh", side_effect=WinixException(code)),
        patch.object(Helpers, "async_login") as login,
    ):
        with pytest.raises(ConfigEntryAuthFailed):
            await async_setup_entry(hass, entry)
    login.assert_not_called()
    assert entry.data == {"username": "username", "refresh_token": "refresh_token"}


def _response(status, body):
    response = MagicMock(status=status)
    response.content.iter_chunked.return_value.__aiter__.return_value = [body]
    ctx = MagicMock()
    ctx.__aenter__.return_value = response
    return ctx


def _json(data, status=200):
    return _response(status, json.dumps(data).encode())


async def test_login_transport(hass):
    """The form password stays in the local challenge handler."""
    client = MagicMock()
    client.post.side_effect = [
        _json(
            {
                "ChallengeName": "PASSWORD_VERIFIER",
                "Session": "sample-session",
                "ChallengeParameters": {"USERNAME": "mock-user"},
            }
        ),
        _json(
            {"AuthenticationResult": {"RefreshToken": "renew", "IdToken": "discard"}}
        ),
    ]
    with (
        patch(
            "custom_components.winix.helpers.async_get_clientsession",
            return_value=client,
        ),
        patch(
            "custom_components.winix.helpers.AWSSRP.process_challenge",
            return_value={"USERNAME": "mock-user"},
        ),
    ):
        assert (
            await Helpers.async_login(hass, "mock-user", "form-only-value") == "renew"
        )
    assert client.post.call_count == 2
    for call in client.post.call_args_list:
        assert call.args[0] == "https://cognito-idp.us-east-1.amazonaws.com/"
        assert call.kwargs["allow_redirects"] is False
        assert b"form-only-value" not in call.kwargs["data"]
    assert (
        json.loads(client.post.call_args.kwargs["data"])["Session"] == "sample-session"
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_discovery_order_and_token_rotation(hass, caplog):
    """Exercise the AWS and mobile request adapters without contacting a service."""
    entry = config_entry(hass)
    client = MagicMock()
    client.post.side_effect = [
        _json(
            {
                "AuthenticationResult": {
                    "AccessToken": "ephemeral-access",
                    "IdToken": "ephemeral-id",
                    "RefreshToken": "rotated",
                }
            }
        ),
        _json({"UserAttributes": [{"Name": "sub", "Value": "synthetic-subject"}]}),
        _json({"IdentityId": "test:identity"}),
        *[_response(200, Helpers.encrypt({"resultCode": "S100"})) for _ in range(3)],
        _response(200, Helpers.encrypt({"deviceInfoList": []})),
    ]
    with (
        patch(
            "custom_components.winix.aiohttp_client.async_get_clientsession",
            return_value=client,
        ),
        patch.object(
            hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.data == {"username": "username", "refresh_token": "rotated"}
    calls = client.post.call_args_list
    assert all(c.kwargs["allow_redirects"] is False for c in calls)
    assert [c.kwargs["headers"]["X-Amz-Target"].split(".")[-1] for c in calls[:3]] == [
        "InitiateAuth",
        "GetUser",
        "GetId",
    ]
    assert calls[2].args[0] == "https://cognito-identity.us-east-1.amazonaws.com/"
    assert [c.args[0] for c in calls[3:]] == [
        "https://us.mobile.winix-iot.com/" + name
        for name in ["registerUser", "init", "checkAccessToken", "getDeviceInfoList"]
    ]
    registration = json.loads(Helpers.decrypt(calls[3].kwargs["data"]))
    assert registration["email"] == "username"
    assert registration["identityId"] == "test:identity"
    assert "ephemeral-access" not in caplog.text
    assert "ephemeral-id" not in caplog.text
    assert "test:identity" not in caplog.text
    assert not hass.services.has_service(WINIX_DOMAIN, "remove_stale_entities")


@pytest.mark.parametrize("status", [302, 307, 308, 401, 500])
async def test_login_does_not_follow_redirects_or_display_errors(status, caplog):
    client = MagicMock()
    client.post.return_value = _json({"message": "private-error-body"}, status)
    with pytest.raises(WinixException) as exc:
        await Helpers.refresh(client, "token-never-logged")
    client.post.assert_called_once()
    assert client.post.call_args.kwargs["allow_redirects"] is False
    for value in ("private-error-body", "token-never-logged"):
        assert value not in str(exc.value) + caplog.text


async def test_oversized_cloud_reply_rejected():
    client = MagicMock()
    client.post.return_value = _response(200, b" " * (1024 * 1024) + b"{}")
    with pytest.raises(WinixException):
        await Helpers.refresh(client, "synthetic")


@pytest.mark.parametrize(
    "invalid", ["", "bad/path", "id?query", "..", "bad#fragment", "a%20b"]
)
def test_identifiers_are_single_segments(invalid):
    with pytest.raises(ValueError):
        AirPurifierDriver(invalid, Mock(), "test:identity")
    with pytest.raises(ValueError):
        AirPurifierDriver("sample-device", Mock(), invalid)


async def test_control_rejects_redirect_without_printing_location(
    mock_airpurifier_driver, caplog
):
    response = Mock(status=307)
    get = mock_airpurifier_driver._client.get = AsyncMock(return_value=response)
    with pytest.raises(HomeAssistantError, match="redirect") as exc:
        await mock_airpurifier_driver.turn_on()
    get.assert_awaited_once()
    assert get.call_args.kwargs["allow_redirects"] is False
    assert "test_identity_id" not in str(exc.value) + caplog.text
    response.release.assert_called_once()


async def test_status_response_bounded(mock_airpurifier_driver):
    response = MagicMock(status=200)
    response.content.iter_chunked.return_value.__aiter__.return_value = [
        b" " * (1024 * 1024),
        b"{}",
    ]
    mock_airpurifier_driver._client.get = AsyncMock(return_value=response)
    with pytest.raises(HomeAssistantError):
        await mock_airpurifier_driver.get_states()
    response.release.assert_called_once()


async def test_poll_unauthorized_requests_reauth(mock_airpurifier_driver):
    import aiohttp

    response = Mock(status=401)
    response.raise_for_status.side_effect = aiohttp.ClientResponseError(
        request_info=Mock(), history=(), status=401, message="private message"
    )
    mock_airpurifier_driver._client.get = AsyncMock(return_value=response)
    with pytest.raises(ConfigEntryAuthFailed) as exc:
        await mock_airpurifier_driver.get_states()
    assert "private message" not in str(exc.value)
