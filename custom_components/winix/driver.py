"""The WinixDriver component."""

import asyncio
import json
import re
from enum import Enum, unique

import aiohttp
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError

from .const import (
    AC_MODE_AUTO,
    AC_MODE_COOL,
    AC_MODE_DEHUMIDIFICATION,
    AC_MODE_FAN_ONLY,
    AC_POWER_DRYING,
    AIRFLOW_HIGH,
    AIRFLOW_LOW,
    AIRFLOW_MEDIUM,
    AIRFLOW_SLEEP,
    AIRFLOW_SUPER,
    AIRFLOW_TURBO,
    ATTR_AC_CURRENT_TEMPERATURE,
    ATTR_AC_FAN_SPEED,
    ATTR_AC_MODE,
    ATTR_AC_POWER,
    ATTR_AC_SWING,
    ATTR_AC_TARGET_TEMPERATURE,
    ATTR_AC_TURBO,
    ATTR_AIR_AQI,
    ATTR_AIRFLOW,
    ATTR_BRIGHTNESS_LEVEL,
    ATTR_CHILD_LOCK,
    ATTR_CURRENT_HUMIDITY,
    ATTR_FILTER_HOUR,
    ATTR_MODE,
    ATTR_PLASMA,
    ATTR_POWER,
    ATTR_POWER_CONSUMPTION,
    ATTR_TARGET_HUMIDITY,
    ATTR_TIMER,
    ATTR_UV_SANITIZE,
    ATTR_WATER_TANK,
    AUTO_DRY_VALUE,
    LOGGER,
    MODE_AUTO,
    MODE_CLOTHES,
    MODE_CONTINUOUS,
    MODE_MANUAL,
    MODE_QUIET,
    MODE_SHOES,
    OFF_VALUE,
    ON_VALUE,
)
from .transport import read_limited

# Modified from https://github.com/hfern/winix to support async operations

RETRY_DELAY = 1  # seconds

HEADERS = {
    "User-Agent": "Dart/3.11 (dart:io)",
}


class WinixTransientError(HomeAssistantError):
    """Raised for transient network errors that may resolve on retry."""


@unique
class BrightnessLevel(Enum):
    """Brightness levels."""

    Level0 = 0
    Level1 = 30
    Level2 = 70
    Level3 = 100


class WinixDriver:
    """Base Winix driver."""

    # pylint: disable=line-too-long
    CTRL_URL = "https://us.api.winix-iot.com/common/control/devices/{deviceid}/{identityid}/{attribute}:{value}"
    STATE_URL = "https://us.api.winix-iot.com/common/event/sttus/devices/{deviceid}"
    CONNECTION_STATE_URL = (
        "https://us.api.winix-iot.com/common/event/connsttus/devices/{deviceid}"
    )
    CONNECTION_STATE_KEY = "connYn"
    CONNECTION_SUCCESS_VALUE = "y"

    category_keys: dict[str, str] | None = None
    state_keys: dict[str, dict[str, str]] | None = None

    def __init__(
        self, device_id: str, client: aiohttp.ClientSession, identity_id: str
    ) -> None:
        """Create an instance of WinixDriver."""
        # IDs occupy individual path segments. Do not accept escapes or query strings.
        if not all(
            isinstance(part, str) and re.fullmatch(r"[a-zA-Z0-9_:-]{1,192}", part)
            for part in (device_id, identity_id)
        ):
            raise ValueError("Invalid Winix identifier")
        self.device_id = device_id
        self._client = client
        self._identity_id = identity_id

    async def _request(
        self, url: str, *, control: bool = False, connection: bool = False
    ) -> dict | None:
        """Keep locations and response bodies out of errors, including tracebacks."""
        error = HomeAssistantError if control else WinixTransientError
        for attempt in range(2):
            try:
                response = await self._client.get(
                    url, headers=HEADERS, timeout=10, allow_redirects=False
                )
                try:
                    response.raise_for_status()
                    if response.status in range(300, 400):
                        raise error("Unexpected redirect from Winix")
                    if control:
                        return None
                    data = json.loads(await read_limited(response))
                    if not isinstance(data, dict) or not isinstance(
                        data.get("headers", {}), dict
                    ):
                        raise error("Invalid response from Winix")
                    return data
                finally:
                    response.release()
            except aiohttp.ClientResponseError as err:
                if err.status == 401 and not control:
                    raise ConfigEntryAuthFailed("Sign in to Winix again") from None
                if connection and err.status == 429:
                    return None
                if control and not attempt and err.status in (500, 503):
                    await asyncio.sleep(RETRY_DELAY)
                    continue
                raise error(f"Failed to download data: HTTP {err.status}") from None
            except TimeoutError:
                raise error("Timeout communicating with Winix") from None
            except (aiohttp.ClientError, ValueError, RecursionError, OSError):
                raise error("Error communicating with Winix") from None
        raise error("Winix request failed")

    async def _rpc_attr(self, attr: str, value: str) -> None:
        """Send only protocol attribute names and values."""
        if not all(
            re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", str(part)) for part in (attr, value)
        ):
            raise HomeAssistantError("Invalid Winix control")
        await self._request(
            self.CTRL_URL.format(
                deviceid=self.device_id,
                identityid=self._identity_id,
                attribute=attr,
                value=value,
            ),
            control=True,
        )

    async def control(self, category: str, state_key: str) -> None:
        """Control the device using semantic category/state names."""
        await self._rpc_attr(
            self.category_keys[category],
            self.state_keys[category][state_key],
        )

    async def get_states(self) -> tuple[dict[str, str | int], dict[str, str], bool]:
        """Read status. HTTP 429 on the connection check is inconclusive."""
        connection = await self._request(
            self.CONNECTION_STATE_URL.format(deviceid=self.device_id), connection=True
        )
        if connection is not None:
            body = connection.get("body")
            connected = (
                body.get(self.CONNECTION_STATE_KEY) if isinstance(body, dict) else None
            )
            if (
                not isinstance(connected, str)
                or connected.lower() != self.CONNECTION_SUCCESS_VALUE
            ):
                return {}, {}, False

        result = await self._request(self.STATE_URL.format(deviceid=self.device_id))
        headers = result.get("headers", {})
        if headers.get("resultMessage") == "no data":
            LOGGER.info("No data received")
            return {}, {}, True

        output = {}
        try:
            payload = result["body"]["data"][0]["attributes"]
        except (KeyError, IndexError, TypeError):
            return {}, {}, True
        if not isinstance(payload, dict):
            return {}, {}, True

        for payload_key, attribute in payload.items():
            for category, local_key in self.category_keys.items():
                if payload_key == local_key:
                    # pylint: disable=consider-iterating-dictionary
                    if category in self.state_keys:
                        for value_key, value in self.state_keys[category].items():
                            if attribute == value:
                                output[category] = value_key
                    elif attribute:
                        try:
                            output[category] = int(attribute)
                        except (TypeError, ValueError, OverflowError):
                            continue

        return output, payload, True


class AirConditionerDriver(WinixDriver):
    """Winix Air Conditioner driver (deviceGroup "Acn01", modelId "AC100")."""

    category_keys = {
        ATTR_POWER_CONSUMPTION: "S06",
        ATTR_AC_CURRENT_TEMPERATURE: "S01",
        ATTR_AC_POWER: "C02",
        ATTR_AC_MODE: "C03",
        ATTR_AC_FAN_SPEED: "C04",
        ATTR_AC_TURBO: "C05",
        ATTR_AC_TARGET_TEMPERATURE: "C07",
        ATTR_AC_SWING: "C10",
    }

    state_keys: dict[str, dict[str, str]] = {
        ATTR_AC_POWER: {OFF_VALUE: "0", ON_VALUE: "1", AC_POWER_DRYING: "2"},
        ATTR_AC_MODE: {
            AC_MODE_AUTO: "01",
            AC_MODE_COOL: "02",
            AC_MODE_FAN_ONLY: "03",
            AC_MODE_DEHUMIDIFICATION: "04",
        },
        ATTR_AC_SWING: {OFF_VALUE: "0", ON_VALUE: "1"},
        ATTR_AC_TURBO: {OFF_VALUE: "0", ON_VALUE: "1"},
    }

    async def turn_on(self) -> None:
        """Turn the device on."""
        await self.control(ATTR_AC_POWER, ON_VALUE)

    async def turn_off(self) -> None:
        """Turn the device off."""
        await self.control(ATTR_AC_POWER, OFF_VALUE)

    async def set_mode(self, mode: str) -> None:
        """Set the operating mode."""
        await self.control(ATTR_AC_MODE, mode)

    async def set_swing(self, on: bool) -> None:
        """Turn left-right swing on or off."""
        await self.control(ATTR_AC_SWING, ON_VALUE if on else OFF_VALUE)

    async def set_target_temperature(self, temperature: int) -> None:
        """Set the target temperature in Celsius."""
        await self._rpc_attr(
            self.category_keys[ATTR_AC_TARGET_TEMPERATURE], str(int(temperature))
        )

    async def set_fan_speed(self, speed: int) -> None:
        """Set fan speed 1-5."""
        await self._rpc_attr(self.category_keys[ATTR_AC_FAN_SPEED], f"{int(speed):02d}")

    async def set_turbo(self, on: bool) -> None:
        """Turn turbo on or off.

        C05 is the only attribute that needs to be written; the device itself
        cascades fan speed (C04) and target temperature (C07) accordingly.
        """
        await self.control(ATTR_AC_TURBO, ON_VALUE if on else OFF_VALUE)


class AirPurifierDriver(WinixDriver):
    """Winix Air Purifier driver."""

    # pylint: disable=line-too-long
    PARAM_URL = "https://us.api.winix-iot.com/common/event/param/devices/{deviceid}"

    category_keys = {
        ATTR_POWER: "A02",
        ATTR_MODE: "A03",
        ATTR_AIRFLOW: "A04",
        ATTR_AIR_AQI: "A05",
        ATTR_PLASMA: "A07",
        ATTR_CHILD_LOCK: "A08",
        ATTR_BRIGHTNESS_LEVEL: "A16",
        ATTR_FILTER_HOUR: "A21",
    }

    state_keys = {
        ATTR_POWER: {OFF_VALUE: "0", ON_VALUE: "1"},
        ATTR_MODE: {MODE_AUTO: "01", MODE_MANUAL: "02"},
        ATTR_AIRFLOW: {
            AIRFLOW_LOW: "01",
            AIRFLOW_MEDIUM: "02",
            AIRFLOW_HIGH: "03",
            AIRFLOW_TURBO: "05",
            AIRFLOW_SLEEP: "06",
            AIRFLOW_SUPER: "08",
        },
        ATTR_CHILD_LOCK: {OFF_VALUE: "0", ON_VALUE: "1"},
        ATTR_PLASMA: {OFF_VALUE: "0", ON_VALUE: "1"},
    }

    async def turn_off(self) -> None:
        """Turn the device off."""
        await self.control(ATTR_POWER, OFF_VALUE)

    async def turn_on(self) -> None:
        """Turn the device on."""
        await self.control(ATTR_POWER, ON_VALUE)

    async def auto(self) -> None:
        """Set device in auto mode."""
        await self.control(ATTR_MODE, MODE_AUTO)

    async def manual(self) -> None:
        """Set device in manual mode."""
        await self.control(ATTR_MODE, MODE_MANUAL)

    async def child_lock_off(self) -> None:
        """Turn child lock off."""
        await self.control(ATTR_CHILD_LOCK, OFF_VALUE)

    async def child_lock_on(self) -> None:
        """Turn child lock on."""
        await self.control(ATTR_CHILD_LOCK, ON_VALUE)

    async def set_brightness_level(self, value: int) -> bool:
        """Set brightness level."""
        if not any(e.value == value for e in BrightnessLevel):
            return False

        await self._rpc_attr(self.category_keys[ATTR_BRIGHTNESS_LEVEL], str(value))
        return True

    async def plasmawave_off(self) -> None:
        """Turn plasmawave off."""
        await self.control(ATTR_PLASMA, OFF_VALUE)

    async def plasmawave_on(self) -> None:
        """Turn plasmawave on."""
        await self.control(ATTR_PLASMA, ON_VALUE)

    async def low(self) -> None:
        """Set speed low."""
        await self.control(ATTR_AIRFLOW, AIRFLOW_LOW)

    async def medium(self) -> None:
        """Set speed medium."""
        await self.control(ATTR_AIRFLOW, AIRFLOW_MEDIUM)

    async def high(self) -> None:
        """Set speed high."""
        await self.control(ATTR_AIRFLOW, AIRFLOW_HIGH)

    async def turbo(self) -> None:
        """Set speed turbo."""
        await self.control(ATTR_AIRFLOW, AIRFLOW_TURBO)

    async def super(self) -> None:
        """Set speed to Super Clean."""
        await self.control(ATTR_AIRFLOW, AIRFLOW_SUPER)

    async def sleep(self) -> None:
        """Set device in sleep mode."""
        await self.control(ATTR_AIRFLOW, AIRFLOW_SLEEP)

    async def get_filter_life(self) -> int | None:
        """Get the total filter life.

        Not called from get_state() — all devices seem to have a max
        9-month filter life, so polling this API is unnecessary.

        This raises HomeAssistantError on communication errors
        """
        result = await self._request(self.PARAM_URL.format(deviceid=self.device_id))
        headers = result.get("headers", {})
        if headers.get("resultMessage") == "no data":
            LOGGER.info("No filter life data received")
            return None

        try:
            attributes = result["body"]["data"][0]["attributes"]
            if attributes:
                return int(attributes["P01"])
        except Exception:  # pylint: disable=broad-except # noqa: BLE001
            return None


class DehumidifierDriver(WinixDriver):
    """Winix Dehumidifier driver."""

    category_keys = {
        ATTR_POWER: "D02",
        ATTR_MODE: "D03",
        ATTR_AIRFLOW: "D04",
        ATTR_TARGET_HUMIDITY: "D05",
        ATTR_CHILD_LOCK: "D08",
        ATTR_CURRENT_HUMIDITY: "D10",
        ATTR_WATER_TANK: "D11",
        ATTR_UV_SANITIZE: "D13",
        ATTR_TIMER: "D15",
    }

    state_keys = {
        ATTR_POWER: {
            OFF_VALUE: "0",
            ON_VALUE: "1",
            AUTO_DRY_VALUE: "2",
        },
        ATTR_MODE: {
            MODE_AUTO: "01",
            MODE_MANUAL: "02",
            MODE_CLOTHES: "03",
            MODE_SHOES: "04",
            MODE_QUIET: "05",
            MODE_CONTINUOUS: "06",
        },
        ATTR_AIRFLOW: {
            AIRFLOW_HIGH: "01",
            AIRFLOW_LOW: "02",
            AIRFLOW_TURBO: "03",
        },
        ATTR_CHILD_LOCK: {
            OFF_VALUE: "0",
            ON_VALUE: "1",
        },
        ATTR_WATER_TANK: {
            OFF_VALUE: "0",  # not full and tank attached
            ON_VALUE: "1",  # full or tank detached
        },
        ATTR_UV_SANITIZE: {
            OFF_VALUE: "0",
            ON_VALUE: "1",
        },
    }

    async def turn_on(self) -> None:
        """Turn the device on."""
        await self.control(ATTR_POWER, ON_VALUE)

    async def turn_off(self) -> None:
        """Turn the device off."""
        await self.control(ATTR_POWER, OFF_VALUE)

    async def set_mode(self, mode: str) -> None:
        """Set operating mode."""
        await self.control(ATTR_MODE, mode)

    async def set_fan_speed(self, speed: str) -> None:
        """Set fan speed."""
        await self.control(ATTR_AIRFLOW, speed)

    async def set_humidity(self, humidity: int) -> None:
        """Set target humidity."""
        await self._rpc_attr(self.category_keys[ATTR_TARGET_HUMIDITY], str(humidity))

    async def child_lock_off(self) -> None:
        """Turn child lock off."""
        await self.control(ATTR_CHILD_LOCK, OFF_VALUE)

    async def child_lock_on(self) -> None:
        """Turn child lock on."""
        await self.control(ATTR_CHILD_LOCK, ON_VALUE)

    async def uv_sanitize_off(self) -> None:
        """Turn UV sanitize off."""
        await self.control(ATTR_UV_SANITIZE, OFF_VALUE)

    async def uv_sanitize_on(self) -> None:
        """Turn UV sanitize on."""
        await self.control(ATTR_UV_SANITIZE, ON_VALUE)

    async def set_timer(self, hours: int) -> None:
        """Set timer in hours (0 to disable)."""
        await self._rpc_attr(self.category_keys[ATTR_TIMER], str(hours))
