# Automation examples

[Documentation index](../README.md)

Three complete automations to copy. To use one, create a new automation in Home Assistant, switch the editor to YAML and paste it in.

The examples use a thermostat named Living Room, so its entities are `climate.living_room`, `sensor.living_room_connection_path` and `sensor.living_room_heating_runtime_today`. Replace them with your own. The thermostat's device page lists them. [Entities and controls](usage.md#entities-and-controls) describes each entity.

The alerts use `persistent_notification.create`, which shows the message in Home Assistant's notification panel on any installation. Replace it with your own notify action to get the message on your phone.

## Hold a lower temperature while everyone is away

Use this to save energy without giving up the thermostat's Mysa schedule. When the last person leaves, it holds a lower temperature. When someone returns, it ends the hold and the thermostat follows its Mysa schedule again.

```yaml
alias: Mysa away hold
description: Hold a lower temperature while nobody is home, then resume the Mysa schedule
triggers:
  - trigger: numeric_state
    entity_id: zone.home
    below: 1
    for: "00:10:00"
    id: away
  - trigger: numeric_state
    entity_id: zone.home
    above: 0
    id: home
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: away
        sequence:
          - action: mysa_local.hold
            target:
              entity_id: climate.living_room
            data:
              temperature: 16
              hvac_mode: heat
      - conditions:
          - condition: trigger
            id: home
        sequence:
          - action: mysa_local.resume_schedule
            target:
              entity_id: climate.living_room
```

- `temperature` is always in °C, even when Home Assistant uses Fahrenheit: 16 means 16 °C (about 61 °F).
- The hold has no `until`, so it lasts until `mysa_local.resume_schedule` ends it.
- Without `hvac_mode`, a hold keeps the thermostat's current mode, so a thermostat that is off stays off. Use a mode the thermostat offers.
- A hold needs a Mysa schedule on the thermostat, a Mysa sign-in and cloud access. Without a schedule the hold is refused. Baseboard V3, Central HVAC and Climate Sensor thermostats can't use holds. See [Manage schedules and holds](schedules.md).
- `zone.home` is Home Assistant's own count of the people at home. It needs at least one person with a device tracker.
- To include more thermostats, list their climate entities under both `entity_id` keys. Each one needs its own Mysa schedule.

## Notify when a thermostat leaves the local connection

Use this to hear about Wi-Fi or network trouble early. The Connection path sensor is `local`, `cloud` or `offline`. This automation sends a notification when a thermostat has been on `cloud` or `offline` for five minutes. Mysa Local raises its own repair notice after 15 minutes; see [reading freshness](behavior.md#reading-freshness).

```yaml
alias: Mysa connection alert
description: Notify when a thermostat has been off the local connection for five minutes
triggers:
  - trigger: state
    entity_id:
      - sensor.living_room_connection_path
    to:
      - cloud
      - offline
    for: "00:05:00"
actions:
  - action: persistent_notification.create
    data:
      title: Mysa connection
      message: "{{ trigger.to_state.name }} is now {{ trigger.to_state.state }}."
mode: queued
```

- Add the Connection path sensor of each thermostat to the `entity_id` list.
- A thermostat that is not paired locally shows `cloud` whenever it works. For one of those, keep only `offline` under `to`.
- If a thermostat often changes to `cloud`, see [common symptoms](troubleshooting.md#common-symptoms).

## Notify when a thermostat has heated for a long time

Use this to catch an open window, a setpoint left too high or a heater that cannot keep up. Heating runtime today counts the hours the heater has run since midnight. This automation sends a notification when the count passes eight hours.

```yaml
alias: Mysa long heating alert
description: Notify when a thermostat has heated for more than eight hours today
triggers:
  - trigger: numeric_state
    entity_id: sensor.living_room_heating_runtime_today
    above: 8
actions:
  - action: persistent_notification.create
    data:
      title: Mysa heating
      message: "{{ trigger.to_state.name }} has passed 8 hours."
```

- The sensor is in hours and resets at local midnight. See [Runtime and energy](usage.md#runtime-and-energy) for how the hours are counted.
- Baseboard V3, Central HVAC and Climate Sensor thermostats have no Heating runtime today sensor.
- To watch for one unbroken run instead of a daily total, use a state trigger on the climate entity's `hvac_action` attribute with `to: heating` and a `for:` duration.
