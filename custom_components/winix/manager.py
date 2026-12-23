"""The Winix component."""

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HassJob, HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import LOGGER, WINIX_DOMAIN
from .device_wrapper import WinixDeviceWrapper
from .driver import WinixTransientError
from .helpers import Helpers, Session
from .model import ModelsInfo

RETRY_INTERVAL_SECONDS = 15
STATE_REFRESH_DELAY = 4


class WinixEntity(CoordinatorEntity):
    """Represents a Winix entity."""

    _attr_has_entity_name = True
    _attr_attribution = "Data provided by Winix"

    def __init__(
        self, wrapper: WinixDeviceWrapper, coordinator: "WinixManager"
    ) -> None:
        """Initialize the Winix entity."""
        super().__init__(coordinator)

        device_stub = wrapper.device_stub

        self._mac = device_stub.mac.lower()
        self.device_wrapper = wrapper

        self._attr_device_info = DeviceInfo(
            identifiers={(WINIX_DOMAIN, self._mac)},
            name=f"Winix {device_stub.alias}",
            manufacturer="Winix",
            model=device_stub.model,
            model_id=device_stub.model_id,
            sw_version=device_stub.sw_version,
        )

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.device_wrapper.is_connected

    def _async_write_state_and_schedule_refresh(self) -> None:
        """Write optimistic state and schedule a delayed coordinator refresh."""
        self.async_write_ha_state()
        async_call_later(
            self.hass,
            STATE_REFRESH_DELAY,
            HassJob(self._async_refresh, cancel_on_shutdown=True),
        )

    async def _async_refresh(self, _: datetime) -> None:
        """Refresh device state from the coordinator."""
        await self.coordinator.async_request_refresh()

        # Notify related entities such as the brightness selection.
        if self.device_wrapper.features.supports_brightness_level:
            self.coordinator.async_update_listeners()


class WinixManager(DataUpdateCoordinator):
    """Representation of the Winix device manager."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        scan_interval: int,
        client,
    ) -> None:
        """Initialize the manager."""

        # Always initialize _device_wrappers in case async_prepare_devices_wrappers
        # was not invoked.
        self._device_wrappers: list[WinixDeviceWrapper] = []
        self._client = client
        self._retry_on_error = False
        self.models: ModelsInfo = ModelsInfo()

        super().__init__(
            hass,
            LOGGER,
            name="WinixManager",
            update_interval=timedelta(seconds=scan_interval),
            config_entry=entry,
        )

    async def _async_update_data(self) -> None:
        """Fetch the latest data from the source. This overrides the method in DataUpdateCoordinator."""

        LOGGER.info("Updating devices")
        failed = False
        updated_device = False
        for device_wrapper in self._device_wrappers:
            try:
                await device_wrapper.update()
                updated_device = True
            except WinixTransientError:
                failed = True

        if not failed:
            self._retry_on_error = False
            return

        # The coordinator suppresses listeners on consecutive failures, even if
        # some wrappers refreshed successfully.
        if updated_device and not self.last_update_success:
            self.async_update_listeners()

        if not self._retry_on_error:
            self._retry_on_error = True
            raise UpdateFailed(
                f"Transient error updating Winix devices, will retry in {RETRY_INTERVAL_SECONDS} seconds",
                retry_after=RETRY_INTERVAL_SECONDS,
            ) from None

        self._retry_on_error = False
        raise UpdateFailed(
            "Retry failed updating Winix devices, resuming normal polling"
        ) from None

    def update_features(self) -> None:
        """Update the supported features based on the current state."""
        for wrapper in self._device_wrappers:
            wrapper.update_features()

    async def prepare_devices_wrappers(self, session: Session) -> None:
        """Use short-lived credentials only during discovery."""
        self._device_wrappers = []
        for stub in await Helpers.get_device_stubs(self._client, session):
            try:
                wrapper = WinixDeviceWrapper(
                    self._client, stub, LOGGER, session.identity_id
                )
            except ValueError:
                LOGGER.warning("Skipping unsupported device")
                continue
            await wrapper.async_initialize(self.models)
            self._device_wrappers.append(wrapper)

    def get_device_wrappers(self) -> list[WinixDeviceWrapper]:
        """Return the device wrapper objects."""
        return self._device_wrappers
