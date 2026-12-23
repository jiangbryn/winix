# Winix for Home Assistant · hardened fork

**Experimental build 2.0.6-hardened.1** based on [iprak/winix v2.0.5](https://github.com/iprak/winix/commit/9ac72cba1de894c860f8dfbbd6c8ca55767b345b). This branch targets Home Assistant Core 2026.12.2 or later. The upstream device reports below describe upstream compatibility. Live sign-in and physical controls for this build still need verification.

## What changed

- Home Assistant no longer installs additional Python packages for this component. Runtime imports use Core's existing libraries and a [fixed subset of pycognito](custom_components/winix/THIRD_PARTY.md). The maintainer must review upstream fixes and update the copied code manually.
- The entry stores a username and a sensitive refresh token. Sign-in uses the Winix US Cognito client. At setup the integration requests temporary credentials, looks up the account subject with GetUser, and registers a Winix session. A rejected session can prompt for sign-in again. Sign-in challenges other than the password verifier are unsupported.
- Requests have timeouts and do not follow redirects. The integration bounds response reads, validates identifier segments and omits raw cloud errors, bodies, URLs and account identifiers from its own logs. Avoid sharing HTTP debug traces or backups.
- The component no longer purges devices or exposes a registry cleanup action. An unavailable entity may later recover.

## Installation and rollback

Use a reviewed commit of the hardened branch. Compare the full contents of `custom_components/winix` with the trusted copy of [component.sha256](component.sha256), including the list of paths. A checksum downloaded alongside a modified build provides no independent assurance. A moving branch or an upstream Marketplace update can replace reviewed code.

Keep a protected backup before switching. This fork uses the same `winix` domain as upstream. Install just one copy. Replace the component directory in full, keeping all license notices. After restarting Core, add Winix or reauthenticate through the Home Assistant UI. A separate Winix account with only shared devices reduces account exposure.

Loading a v1 entry migrates it to schema v2 and drops the stored password and short-lived tokens. Earlier backups may still contain them. To return to upstream, restore the matching pre-migration component and config from a protected backup or remove and recreate the entry using the UI. Never edit Home Assistant's storage files by hand.

The integration remains cloud-dependent and runs inside Core. It has the same process permissions as other custom integrations. This fork does not isolate Home Assistant or control Core's own dependency updates.

## Development checks

Use an isolated Python 3.14 environment with `pytest-homeassistant==2026.12.2` and the matching [Core package constraints](https://github.com/home-assistant/core/blob/2026.12.2/homeassistant/package_constraints.txt). Run `python -m pytest -q` from the project root. The tests use synthetic credentials and simulated network responses. Do not provide real accounts.

## Upstream device notes


A custom component to interact with Winix air purifiers, dehumidifiers, and air conditioners.

Air purifiers: confirmed on [C545](https://www.winixamerica.com/product/certified-refurbished-c545-air-purifier/), [C610](https://www.winixamerica.com/product/c610/), and [Tower Prime APRM833-JWK](https://www.winix.com/product/1211); reported to work on [AM90](https://www.winixamerica.com/product/am90/), [HR1000](https://www.amazon.com/Winix-HR1000-5-Stage-Enabled-Cleaner/dp/B01FWS0HSY), [C909](https://www.costco.com/winix-c909-4-stage-air-purifier-with-wi-fi-%2526-plasmawave-technology.product.100842491.html), [T800](https://winixeurope.eu/air-purifiers/winix-t800-wifi/), [T810](https://www.winixamerica.com/product/t810/), [5510](http://winixamerica.com/product/5510/), [5520](http://winixamerica.com/product/5520/), [9800](https://www.winixamerica.com/product/9800/), [T500](https://www.winixamerica.com/product/t500/)…
Dehumidifiers: confirmed on [DXWE210](https://www.winix.com/product/1689) (Korean page). Other models in the `DXW*21*` family are likely compatible.

### Air Purifier

The integration provides sensors and controls for the purifier:

  <img height="400" alt="Screenshot 2026-11-01 151211" src="https://github.com/user-attachments/assets/86783fdf-4504-475c-9dbd-168befb317cc" />


Sensor entities are created according to the device model, so the available sensors vary. Supported models may expose PM1.0, PM2.5, or PM10 measurements and their corresponding `Good`, `Fair`, `Poor`, or `Very Poor` level; gas sensor readings and levels; ambient brightness; RPM; or CO2. The `Air Purification Index` sensor is available on supported models and reports a percentage. The older `Air QValue` and `AQI` sensors are no longer created.

| Model IDs | Model-specific sensors |
| --------- | ---------------------- |
| `T500_AU`, `ZEROS_EU`, `T500_EU`, `ZEROS_GB`, `T500_GB`, `ZEROS_ID`, `T500_ID`, `TOWER_Q`, `ZEROS_TW`, `T500_TW` | PM10, PM10 Level, Ambient Brightness |
| `C610_AU`, `C5_AU`, `A400_US`, `C610_US`, `C545`, `C909`, `T500_US`, `9800`, `AZSUUS`, `C5_ID`, `T500_JP`, `C5`, `XLC`, `NK105` | Gas Sensor, Gas Sensor Level, Ambient Brightness |
| `T800_AU`, `T1000_AU`, `T800_ID`, `T1000_KR`, `XQLASER`, `XQ20`, `XQ`, `T800_TW`, `TOWERXQ_WA`, `XQPRO_WA` | PM2.5, PM2.5 Level, Gas Sensor, Gas Sensor Level, Ambient Brightness |
| `5520_AU`, `5530_US`, `5520_US`, `5510_US` | Gas Sensor, Gas Sensor Level, Ambient Brightness, RPM |
| `C710_US` | PM2.5, PM2.5 Level, Ambient Brightness, Air Purification Index |
| `T800_US`, `T800_EU`, `T800_GB`, `T800_JP` | PM2.5, PM2.5 Level, Ambient Brightness |
| `T1000_PPS` | PM2.5, PM2.5 Level, Gas Sensor, Gas Sensor Level, Ambient Brightness, CO2 |
| `PRIMEKOR`, `MASTERKOR` | PM1.0, PM1.0 Level, PM2.5, PM2.5 Level, PM10, PM10 Level, Gas Sensor, Gas Sensor Level, Ambient Brightness |
| `AZPUEU`, `TITAN`, `HERA`, `T1` | PM10, PM10 Level, Gas Sensor, Gas Sensor Level, Ambient Brightness |
| `AC100`, `AC101` | Indoor Temperature, Outdoor Temperature, Indoor Fan Speed, Outdoor Fan Speed, Current Compressor Speed, Power Consumption |

The table lists the sensors in each model's profile. A sensor is only created when the device reports its attribute at the time the integration loads, so a device can end up with fewer sensors than listed. For example, some AM90 (`AZSUUS`) units report Gas Sensor Level but not Gas Sensor or Ambient Brightness. If the device returns no data when the integration loads, every sensor in its profile is created. Reload the integration to pick up an attribute the device only starts reporting later.


- `Filter Life` and `Max Filter Life` are additionally created for all air purifiers. The `Filter Life` sensor reports the remaining filter life as a percentage. Its calculation uses the model's filter lifetime, which is 9 months by default and may differ by model. The sensor also exposes `operating_hours` and `filter_replace_date` attributes. `Max Filter Life` reports that lifetime in hours.
- Tower Prime APRM833-JWK exposes its Super Clean mode as the highest fan-speed percentage.

- The fan entity supports speed and preset modes.
- The `Child Lock` switch toggles the device's child lock, exposed only on devices that report support for the feature.
- Available custom services include `winix.plasmawave_off`, `winix.plasmawave_on` and `winix.plasmawave_toggle`.
- If the device supports brightness adjustment, a selection entity is available. The brightness level can only be adjusted while the purifier is running.


### Dehumidifier

- DXWE210 will generate 7 entities.

  <img width="200" alt="dehumidifier_entities" src="https://github.com/user-attachments/assets/351e9887-8d8b-4ad7-a360-77662e991473" />

- The `humidifier` entity is the primary control for the dehumidifier device.
  - Powers the device on or off.
    - Treats the `auto-dry` power state as off. It is represented by the `Auto Dry` binary sensor.
  - Sets the operating mode: `Auto`, `Manual`, `Clothes`, `Shoes`, `Quiet`, or `Continuous`.
  - Sets the target humidity, in the 35–70 % range with 5 % steps.
  - Reports the current humidity from the device's sensor.
- The `Fan Speed` select sets the fan to `low`, `high`, or `turbo`.
- The `Auto Dry` binary sensor reflects the internal drying cycle, which runs while the device is powered off.
- The `Water Tank` binary sensor reports a problem state when the tank is full or detached.
- The `Timer` number entity sets an off-timer between 0 and 24 hours.
- The `Child Lock` switch toggles the device's child lock, exposed only on devices that report support for the feature.
- The `UV Sanitize` switch toggles UV sanitization, exposed only on devices that report support for the feature.

### Air Conditioner

- Supports the [AC100](https://www.winix.com/product/list/006) window/portable air conditioner (`productGroup: "Acn01"`).
- The `climate` entity is the primary control for the air conditioner.
  - Powers the device on/off.
  - Sets the operating mode: `Auto`, `Cool`, `Fan only`, or `Dry`. (The device has no heating capability, so `Heat` is intentionally not exposed.)
  - Sets the target temperature, 18–30 °C in 1 °C steps.
  - Reports the current room temperature from the device's sensor.
- The fan mode supports speeds `1`–`5` plus `turbo`.
- Swing mode toggles left-right oscillation.
- Real-time power consumption is exposed as a separate `sensor` entity (device_class `power`).

### General Notes

- For all device types, the data is fetched every 30 seconds.
- If devices are added/removed, then you would have to reload the integration.

- Winix **does not support** simultaneous login from multiple devices. If you logged into the mobile app after configuring HomeAssistant, then the HomeAssistant session gets flagged as invalid and vice-versa.

  - To maintain access to both the app and Home Assistant, you can set up a second account. Use this second account for Home Assistant while keeping your main account logged in on your mobile app.

    Create a second Winix account with no devices linked. Then from your main account, navigate to `Device Settings > Device Sharing > Add a user` and invite the second account.


## Language Support

Entity names and states are displayed in the language configured in Home Assistant. English and Korean are verified; German, French, Dutch, and Japanese are machine-translated. Corrections are welcome via pull request.

## Breaking Changes

- Sensor entities are now defined per device model. The older `Air QValue` and `AQI` sensors have been removed and replaced with model-specific sensors; update any automations or dashboards that refer to the old entities.
- [1.1.0](https://github.com/iprak/winix/releases) changed the sensor implementation; older sensor entities may have different IDs.

- [1.0.0](https://github.com/iprak/winix/releases) introduced config flow; the previous YAML-based setup is no longer supported. Remove the old setup and configure the integration as described in the `Installation` section.
