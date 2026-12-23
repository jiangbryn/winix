"""Winix cloud operations. Do not log response bodies or endpoint paths."""

import json
from binascii import crc32
from dataclasses import dataclass
from typing import Any

import aiohttp
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ._cognito import AWSSRP
from .const import DEFAULT_POST_TIMEOUT
from .stub import MyWinixDeviceStub
from .transport import read_limited

# Same public mobile client and US region as upstream v2.0.5.
_COGNITO_APP_CLIENT_ID = "5rjk59c5tt7k9g8gpj0vd2qfg9"
_COGNITO_IDENTITY_POOL_ID = "us-east-1:84008e15-d6af-4698-8646-66d05c1abe8b"
_COGNITO_USER_POOL_ID = "us-east-1_Ofd50EosD"

_IDP = "https://cognito-idp.us-east-1.amazonaws.com/"
_IDENTITY = "https://cognito-identity.us-east-1.amazonaws.com/"
_MOBILE = "https://us.mobile.winix-iot.com/"
_MOBILE_HEADERS = {
    "Content-Type": "application/octet-stream",
    "Accept": "application/octet-stream",
    "User-Agent": "Dart/3.11 (dart:io)",
}
_AUTH_ERRORS = frozenset(
    {"NotAuthorizedException", "UserNotFoundException", "400", "900"}
)


class WinixException(HomeAssistantError):
    """Expose only known codes. Cloud error messages may contain personal data."""

    def __init__(self, code: str = "") -> None:
        self.result_code = code if code in _AUTH_ERRORS else ""
        super().__init__(
            "Winix authentication failed"
            if self.result_code
            else "Winix request failed"
        )


@dataclass(frozen=True, repr=False)
class Session:
    """Ephemeral credentials for discovery, never serialized into config entries."""

    access_token: str
    uuid: str
    identity_id: str


def _required(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise WinixException()
    return value


def _device_uuid(subject: str) -> str:
    """Keep the mobile identifier compatible with hfern/winixctl."""
    raw = subject.encode()
    first = crc32(b"github.com/hfern/winixctl" + raw)
    second = crc32(b"HGF" + raw)
    return f"{first:08x}{second:08x}"


async def _post(
    client: aiohttp.ClientSession, url: str, headers: dict, data: bytes
) -> tuple[int, bytes]:
    """Send credentials only to the chosen endpoint. Never follow a redirect."""
    try:
        async with client.post(
            url,
            data=data,
            headers=headers,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=DEFAULT_POST_TIMEOUT),
        ) as response:
            if 300 <= response.status < 400:
                raise WinixException()
            return response.status, await read_limited(response)
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        raise WinixException() from None


def _object(body: bytes) -> dict:
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        raise WinixException() from None
    if not isinstance(value, dict):
        raise WinixException()
    return value


async def _cognito(
    client: aiohttp.ClientSession, operation: str, **fields: Any
) -> dict:
    """Call the two public AWS JSON 1.1 services without host AWS credentials."""
    if operation == "GetId":
        url, service = _IDENTITY, "AWSCognitoIdentityService"
    else:
        url, service = _IDP, "AWSCognitoIdentityProviderService"
    status, body = await _post(
        client,
        url,
        {
            "Content-Type": "application/x-amz-json-1.1",
            "X-Amz-Target": f"{service}.{operation}",
        },
        json.dumps(fields).encode(),
    )
    result = _object(body)
    if status != 200:
        raise WinixException(str(result.get("__type", "")).split("#")[-1])
    return result


def _tokens(result: dict) -> dict:
    tokens = result.get("AuthenticationResult")
    if not isinstance(tokens, dict):
        raise WinixException(
            "NotAuthorizedException" if result.get("ChallengeName") else ""
        )
    return tokens


class Helpers:
    """Utility functions for the Winix mobile protocol."""

    # Key and IV used by the Winix mobile app for AES-256-CBC encryption/decryption.
    # See https://github.com/regaw-leinad/winix-api/blob/main/src/account/winix-crypto.ts
    _AES_KEY = bytes.fromhex(
        "84be38f854e320dd4a0a8c7fe0f3a9b84c288445916933fc222465bbd5a518d0"
    )
    _AES_IV = bytes.fromhex("dfd55f316e72e97b905f8739005c99a7")

    _MOBILE_APP_METADATA = {
        "osType": "android",
        "osVersion": "29",
        "mobileLang": "en",
        "appVersion": "1.5.7",
        "mobileModel": "SM-G988B",
    }

    @staticmethod
    def encrypt(payload: dict[str, Any]) -> bytes:
        """Encode an upstream mobile request with Core's cryptography package."""
        padder = padding.PKCS7(algorithms.AES.block_size).padder()
        data = padder.update(json.dumps(payload).encode()) + padder.finalize()
        encryptor = Cipher(
            algorithms.AES(Helpers._AES_KEY), modes.CBC(Helpers._AES_IV)
        ).encryptor()
        return encryptor.update(data) + encryptor.finalize()

    @staticmethod
    def decrypt(ciphertext: bytes) -> bytes:
        """Decode an upstream mobile response."""
        try:
            decryptor = Cipher(
                algorithms.AES(Helpers._AES_KEY), modes.CBC(Helpers._AES_IV)
            ).decryptor()
            padded = decryptor.update(ciphertext) + decryptor.finalize()
            unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
            return unpadder.update(padded) + unpadder.finalize()
        except ValueError:
            raise WinixException() from None

    @staticmethod
    async def async_login(hass: HomeAssistant, username: str, password: str) -> str:
        """Perform an interactive login and return only the renewable credential."""
        client = async_get_clientsession(hass)
        try:
            login = await hass.async_add_executor_job(
                AWSSRP,
                username,
                password,
                _COGNITO_USER_POOL_ID,
                _COGNITO_APP_CLIENT_ID,
            )
            params = login.get_auth_params()
            initial = await _cognito(
                client,
                "InitiateAuth",
                ClientId=_COGNITO_APP_CLIENT_ID,
                AuthFlow="USER_SRP_AUTH",
                AuthParameters=params,
            )
            if initial.get("ChallengeName") != "PASSWORD_VERIFIER":
                raise WinixException("NotAuthorizedException")
            answer = await hass.async_add_executor_job(
                login.process_challenge, initial["ChallengeParameters"], params
            )
            reply = await _cognito(
                client,
                "RespondToAuthChallenge",
                ClientId=_COGNITO_APP_CLIENT_ID,
                ChallengeName="PASSWORD_VERIFIER",
                ChallengeResponses=answer,
                **({"Session": initial["Session"]} if "Session" in initial else {}),
            )
            return _required(_tokens(reply), "RefreshToken")
        except WinixException:
            raise
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            RuntimeError,
        ):
            raise WinixException() from None

    @staticmethod
    async def refresh(client: aiohttp.ClientSession, token: str) -> dict:
        """Exchange a refresh token at setup. Never fall back to a stored password."""
        return _tokens(
            await _cognito(
                client,
                "InitiateAuth",
                ClientId=_COGNITO_APP_CLIENT_ID,
                AuthFlow="REFRESH_TOKEN_AUTH",
                AuthParameters={"REFRESH_TOKEN": token},
            )
        )

    @staticmethod
    async def open_session(
        client: aiohttp.ClientSession, username: str, tokens: dict
    ) -> Session:
        """Look up the authenticated subject and establish the Winix mobile session."""
        access = _required(tokens, "AccessToken")
        identity_token = _required(tokens, "IdToken")
        profile = await _cognito(client, "GetUser", AccessToken=access)
        attributes = profile.get("UserAttributes")
        if not isinstance(attributes, list):
            raise WinixException()
        subject = next(
            (
                _required(attr, "Value")
                for attr in attributes
                if isinstance(attr, dict) and attr.get("Name") == "sub"
            ),
            None,
        )
        if not subject:
            raise WinixException()
        uuid = _device_uuid(subject)
        identity = await _cognito(
            client,
            "GetId",
            IdentityPoolId=_COGNITO_IDENTITY_POOL_ID,
            Logins={
                f"cognito-idp.us-east-1.amazonaws.com/{_COGNITO_USER_POOL_ID}": identity_token
            },
        )
        identity_id = _required(identity, "IdentityId")
        base = {"accessToken": access, "uuid": uuid}
        mobile = {**base, **Helpers._MOBILE_APP_METADATA, "identityId": identity_id}
        await Helpers._mobile(client, "registerUser", {**mobile, "email": username})
        await Helpers._mobile(client, "init", {**base, "region": "US"})
        await Helpers._mobile(client, "checkAccessToken", mobile)
        return Session(access, uuid, identity_id)

    @staticmethod
    async def _mobile(
        client: aiohttp.ClientSession, method: str, payload: dict
    ) -> dict:
        status, body = await _post(
            client, _MOBILE + method, _MOBILE_HEADERS, Helpers.encrypt(payload)
        )
        if status in (401, 403):
            raise WinixException("NotAuthorizedException")
        data = _object(Helpers.decrypt(body))
        code = str(data.get("resultCode", ""))
        if status != 200 or code in _AUTH_ERRORS:
            raise WinixException(code)
        return data

    @staticmethod
    async def get_device_stubs(
        client: aiohttp.ClientSession, session: Session
    ) -> list[MyWinixDeviceStub]:
        """List devices for this authenticated account."""
        response = await Helpers._mobile(
            client,
            "getDeviceInfoList",
            {"accessToken": session.access_token, "uuid": session.uuid},
        )
        devices = response.get("deviceInfoList")
        if not isinstance(devices, list) or not all(
            isinstance(item, dict) for item in devices
        ):
            raise WinixException()
        return [
            MyWinixDeviceStub(
                id=_required(item, "deviceId"),
                mac=_required(item, "mac"),
                alias=item.get("deviceAlias"),
                location_code=item.get("deviceLocCode"),
                filter_replace_date=item.get("filterReplaceDate"),
                model=item.get("modelName"),
                model_id=item.get("modelId"),
                sw_version=item.get("mcuVer"),
                product_group=_required(item, "productGroup"),
            )
            for item in devices
        ]
