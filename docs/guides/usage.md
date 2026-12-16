# Entities, options, and account management

[Documentation index](../README.md)

## Entities and controls

Entities depend on the thermostat's capabilities and reported data. The [newer-model subset](../compatibility.md#experimental-models) excludes the deferred extras listed there. Local controls use cloud fallback where listed, provided the thermostat is on your account and cloud access is enabled.

| Entity or control | Connection | Behavior |
|---|---|---|
| Climate and room temperature | Local, with cloud fallback | Setpoint, supported modes, room temperature and reported heating state; also creates a separate temperature sensor |
| AC fan speed and swing | Cloud | Fan speed plus vertical and horizontal swing, where the remote supports them |
| Central HVAC fan speed | Cloud | A separate Fan speed select with the speeds the thermostat advertises for its current mode, out of Off, Speed 1 to 7, Sleep and Auto. Fan on, auto and off stay on the climate entity. Unavailable in a mode with no fan speeds. Untested on hardware; see [Central HVAC](../compatibility.md#central-hvac) |
| Humidity | MQTT, with cloud fallback | Also shown on the climate entity; see the [MQTT guide](../mqtt.md) |
| Illuminance | Local only | Lux from the thermostat's HomeKit light sensor. Created only when the paired accessory advertises one (reported on In-Floor `INF-V1-0`, not verified on hardware); unavailable while HomeKit is down |
| Display units | Local, with cloud fallback | Celsius or Fahrenheit on the thermostat's screen; does not change Home Assistant's units |
| Identify | Local | Signals the thermostat so you can identify it |
| Button lock | Cloud | Locks or unlocks the thermostat's buttons |
| Wake and sleep brightness | Cloud | Five-percent steps; wake is at least 10% and sleep cannot exceed wake |
| Lowest and highest setpoint | Cloud | Hardware limits, also used by the climate entity |
| Temperature offset | Cloud | Adjusts the temperature used for control and the reported room temperature |
| Heater type | Cloud | Baseboard or fan forced on models that support those profiles |
| Heating duty cycle | MQTT, with cloud fallback | Numeric percentage when reported; its `source` attribute identifies the current source |
| Heating runtime today | Observed heating state, optionally supplemented by cloud history | Resets at midnight; see [Runtime and energy](#runtime-and-energy) |
| Heater power and energy | Calculated | Created when you set a heater wattage; a fresh numeric duty cycle refines estimated power |
| Firmware update | Cloud | Checks for updates; installation is optional |
| Connection path | Integration status | `local`, `cloud` or `offline` |

Other status entities show HomeKit pairing, Mysa account membership, cloud connectivity and schedule hold. The Wi-Fi signal sensor is disabled by default; enable it from the device's entity list when needed.

These diagnostic sensors are also disabled by default. Each is created only when the thermostat's cloud state reports its value (all four were confirmed on a Baseboard Lite, firmware 3.17.5.13), and is unavailable while the cloud reading it came from is older than the [freshness window](behavior.md#reading-freshness):

| Sensor | Unit | Notes |
|---|---|---|
| Core temperature | °C | The thermostat's internal temperature, above room temperature |
| Free memory | bytes | Free firmware memory |
| Line voltage | V | From Mysa's power report when it has one, which can stay unchanged for a day; unavailable while that report is stale |
| Highest recorded load current | A | The highest load current the thermostat has seen, not what it draws now |

### Fahrenheit

Mysa stores setpoints in °C and accepts only its 0.5 °C steps. When Home Assistant's unit system uses Fahrenheit, the climate entity and the lowest and highest setpoint numbers work in whole °F, as in the Mysa app:

- Setpoints show as whole °F, rounded halfway up like the app, so 22.5 °C shows as 73 °F.
- A degree you pick is rounded to the thermostat's step before it is sent, and shows the same afterwards.
- Picking the whole °F a setpoint already shows sends nothing: at 22.5 °C (73 °F), choosing 73 keeps 22.5 °C rather than sending 23 °C. This applies to each side of a heat/cool pair, but not when the same action also changes the mode.
- Seven 0.5 °C steps between 5 and 40 °C have no whole °F of their own (7.5, 12.5, …, 37.5 °C). You can't pick them in °F; one set in the Mysa app shows as the °F above it (22.5 °C as 73 °F). A 21.5 °C highest setpoint lets the card go up to 71 °F. A 22.5 °C one shows as 73 °F, so the card goes up to 73 °F, and picking 73 gives 22.5 °C.
- On a thermostat whose step is coarser than 1 °F (a Mini-Split AC or a Central HVAC range with a 1 °C step), a + or − on the card always moves the setpoint by one of its steps, even when the next whole °F would round back to the current setpoint: + from 73 °F (23 °C) goes to 75 °F (24 °C). Only a person's change does this. A value set by an automation, or by a script an automation runs, goes to the nearest setpoint, so one that keeps asking for 74 °F settles on 23 °C (73 °F).
- A target outside the thermostat's range is set to the nearest limit, with a logbook entry saying what was asked for and what was set. This only happens when the requested mode has a narrower range than the card shows, as on Central HVAC.
- The temperature offset stays in °C (±5 in 0.5 steps). To see it in °F, change the unit in the entity's settings; Home Assistant then converts it as a difference.
- The `hold` and `set_schedule` actions take temperatures in °C; see [Manage schedules and holds](schedules.md).

Switching Home Assistant's unit system takes effect at once. The temperature sensor is still converted by Home Assistant as usual.

## Options and account management

### Integration options

Open Mysa Local's options, then Cloud and polling.

| Option | Default | Effect |
|---|---|---|
| Use Mysa cloud | Enabled after sign-in | Required for MQTT; allows cloud settings, data and fallback control |
| Cloud poll interval | 60 seconds | Reads state for all thermostats; accepts 30–300 seconds |
| Live mode during local outages | On | Requests faster readings while a locally paired thermostat's LAN connection is down |
| Live MQTT readings | On | Master switch for every thermostat; see the [MQTT guide](../mqtt.md) for the per-device option and fallback behavior |
| Advanced → Allow firmware installs | Off | Allows the Firmware update entity to start an offered update |

Turning cloud access off disables cloud-only entities while keeping their entity IDs, names, areas and history. Your sign-in is retained. Turning it back on restores entities disabled by the integration; entities you disabled yourself stay disabled. A thermostat configured only through the cloud is unavailable while cloud access is off.

Firmware installation has not been verified with an available update. See the [validation limits](../implementation/progress.md#mgt-quality-04) and [firmware reference](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/reference/protocol/firmware-and-connectivity.md#firmware).

The options menu also provides sign-in, sign-out and Thermostats on my Mysa account. The account table is read-only: it shows both names and whether each thermostat is paired locally, uses only the cloud or has not been added to Home Assistant.

### Saved sign-in

By default, Mysa Local stores your email and refresh token after sign-in. It renews short-lived API tokens automatically. If the saved sign-in expires or is revoked, Home Assistant asks you to sign in again; local control continues.

Select Save my password to let the integration sign in again automatically. This is optional and off by default. The password is stored unencrypted in Home Assistant's configuration. To change the choice, sign out and sign in again. Signing out deletes the token and any saved password.

### Per-thermostat settings

On the integration page, open the thermostat's menu → **Settings and status**. Choose **Settings** to change heater wattage, heating runtime, or MQTT for a standard thermostat; experimental cloud-only models have a separate **Live MQTT readings** menu item. This page also shows local pairing and Mysa account membership. From there you can:

- Set heater wattage and choose whether cloud history contributes to heating runtime.
- Turn **Use live MQTT readings** on or off for this thermostat. It is on by default; cloud access and the integration-level option must also be enabled. See the [MQTT guide](../mqtt.md) for the menu location on experimental cloud-only models.
- Pair a thermostat locally with its HomeKit code.
- Add it to or remove it from your Mysa account.
- Copy its Mysa app name to Home Assistant or rename it in Mysa to match Home Assistant.

Remove from my Mysa account attempts to detach the thermostat's Mysa schedules and remove its shortcut actions before deleting the account record. Cleanup errors are logged and do not stop the removal. If paired locally, HomeKit control remains available. A thermostat without local pairing becomes unreachable.

Re-adding sends the name, home and time zone without the newer app's settings defaults. This avoids explicitly overwriting settings such as heater type. The live tests and limits of settings retention are described under [Adding and removing devices](../cloud-workflows.md#adding-and-removing-devices).

Deleting a thermostat from Home Assistant removes Mysa Local's HomeKit pairing. It does not remove the thermostat from your Mysa account. See [Remove Mysa Local](#remove-mysa-local).

## Remove Mysa Local

Remove thermostats and the integration in Home Assistant before you uninstall the files. Unpairing is done by Mysa Local, so it cannot happen once the files are gone.

### Remove one thermostat

1. Open Settings → Devices & services → Mysa Local.
2. Open the thermostat's menu and choose **Delete**.

This removes the thermostat's device and entities from Home Assistant. If it was paired locally, Mysa Local unpairs it, so it can be paired with another HomeKit controller or with Mysa Local again, and forgets its [remembered HomeKit code](setup.md#remembering-setup-codes). The other thermostats and your Mysa sign-in are kept.

The thermostat stays on your Mysa account, with its Mysa schedule. To take it off the account as well, use **Remove from my Mysa account** under [per-thermostat settings](#per-thermostat-settings) before you delete it, or remove it in the Mysa app.

### Remove the integration

1. Open Settings → Devices & services → Mysa Local.
2. Open the integration's menu and choose **Delete**.

This unpairs every locally paired thermostat, forgets all remembered HomeKit codes and discards the [saved Mysa sign-in](#saved-sign-in), including a saved password. The thermostats stay on your Mysa account and keep their Mysa schedules. To keep the sign-in, remove thermostats one at a time instead.

### If a thermostat could not be unpaired

Unpairing needs the thermostat to answer on your network, and Mysa Local waits 15 seconds for it. If the thermostat was offline or unreachable, Home Assistant still removes it, but the thermostat keeps the old pairing and refuses a new one. The same happens when a thermostat is deleted while Mysa Local is disabled or has failed to start. Reset the thermostat before pairing it again: see "Pairing fails after removing the thermostat from HA" under [common symptoms](troubleshooting.md#common-symptoms). On a Baseboard V1, V2 or Lite a reset also removes its Wi-Fi, schedule and settings, so it must be set up again. See [resetting](../compatibility.md#things-that-apply-to-every-model).

### Uninstall the files

1. Remove the integration as described above.
2. In Marketplace or HACS, open Mysa Local and remove it. For a manual installation, delete the `custom_components/mysa_local` directory from your Home Assistant configuration directory.
3. Restart Home Assistant.

## Runtime and energy

Heating runtime today counts the time HomeKit reports the heater running. The option "Use the thermostat's own heating runtime" is enabled by default. When cloud access is available, it supplements that count with Mysa's history, including periods when Home Assistant was down. Cloud runtime is fetched every 15 minutes. During cloud fallback, the total advances with these measured history updates; fractional duty-cycle readings do not extend the local relay count. Without cloud history, the count pauses until HomeKit recovers. The displayed total keeps the larger count and does not decrease within a day.

Set Heater wattage to the combined rated wattage of the heaters controlled by that thermostat. A positive value adds power and energy sensors; zero turns them off. A fresh MQTT duty-cycle fraction refines estimated power; otherwise the existing local or cloud fallback applies. See the [MQTT guide](../mqtt.md) for the source order. Energy is runtime multiplied by wattage and can be used in the Energy dashboard. These are estimates, not electrical measurements. Runtime and energy update once a minute and reset at local midnight.

## Privacy

Mysa Local stores HomeKit pairing keys and the Mysa credentials described under [Saved sign-in](#saved-sign-in). Sign-in uses SRP, so the password itself is not sent to Mysa.

With cloud access disabled, the integration stops contacting Mysa's servers. The thermostat may still maintain its own cloud connection; this option does not change its network access.

Downloaded diagnostics redact stored credentials, pairing keys, addresses, serial numbers, device names and account identifiers. Command history uses anonymous thermostat labels and generated correlation IDs. Only known semantic fields enter history; arbitrary server fields, request/response bodies and exception text are omitted. Integration debug messages use the same sanitized history events. Home Assistant and third-party libraries can still log personal data, so review both downloads before sharing.
