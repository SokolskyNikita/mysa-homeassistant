# Home Assistant integration and management coverage

Last reviewed: **2026-11-15**

Documentation reconciled: **2026-10-14**

Integration version: **Mysa Local 1.0.0**

Most statuses were assessed on **2026-10-12 / 0.6.0**. MGT-COMMAND-06 and MGT-COMMAND-09 were reviewed again for 0.9.0, 0.9.1 and 0.9.2, and MGT-QUALITY-02 counts community hardware reports up to 2026-11-15. Other rows keep their 0.6.0 assessment; historical observations retain their own release dates.

This tracker covers how the Home Assistant integration selects state, routes and
confirms commands, manages setup and recovery, and verifies model behavior. The
standalone [Mysa client API inventory](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/api-coverage.md)
owns direct request methods, codecs, parsers, and protocol evidence. The two
maps have independent rows and percentages.

<!-- api-progress:start -->
![Integration & management: 36 of 45 implemented (80 percent)](management-progress.svg)

**01 Integration & management:** 36 of 45 known rows fully implemented (80%). Partial: 7; missing: 2.

| Layer | Category | Implemented | Partial | Missing | Total |
| --- | --- | ---: | ---: | ---: | ---: |
| Integration & management | State selection | 9 | 1 | 1 | 11 |
| Integration & management | Command handling | 9 | 1 | 0 | 10 |
| Integration & management | Lifecycle & recovery | 9 | 0 | 0 | 9 |
| Integration & management | Managed workflows | 7 | 1 | 1 | 9 |
| Integration & management | Verification | 2 | 4 | 0 | 6 |
<!-- api-progress:end -->

[Open the management map at full size](management-progress.svg). Each tile is
one HA acceptance row; the tooltip gives its stable ID, requirement, and status.
Empty layout space is not a missing requirement.

## How to read the map

| Status | Meaning |
| --- | --- |
| Implemented | The named integration behavior is implemented with the cited regression or validation evidence. |
| Partial | Useful handling exists, but a named correctness, workflow, or validation gap remains. |
| Missing | The named requirement has not been implemented or demonstrated. |

Only **Implemented** counts toward the management percentage. It measures the
explicit acceptance rows below, including hardware validation obligations; it
does not mean bug-free or support for every Mysa model. Adding a newly found
requirement can lower the score.

## Scope and evidence

These rows cover the current integration's state selection, command handling,
lifecycle, managed workflows, and verification obligations. They do not repeat
the client method inventory or invent an integration requirement for every
unsupported Mysa app feature. Raw API support does not itself prove source
selection, command confirmation, model suitability, or physical behavior.

Raw MQTT protocol support is counted in the client inventory's
[API-READ-25](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/api-coverage.md#api-read-25).
HA source selection, lifecycle, and settings are counted here in MGT-STATE-11,
MGT-LIFECYCLE-09, and MGT-WORKFLOW-09. See the [HA MQTT guide](../mqtt.md) for
integration behavior and hardware evidence, and the
[client MQTT guide](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/reference/protocol/mqtt.md)
for protocol details.

See [research and hardware limits](#research-and-hardware-limits) for dated model evidence.

## Integration and management inventory

IDs beginning with `MGT-` are stable requirement identifiers. Each row names
integration behavior or an acceptance criterion and links to its code, regression
evidence, and explicit remaining gaps.

### STATE — source selection and trustworthy state

| ID | Concrete requirement | Status | Linked code/tests and explicit remaining gaps |
| --- | --- | --- | --- |
| <a id="mgt-state-01"></a>MGT-STATE-01 | Prefer a healthy local HomeKit temperature/action path; switch to cloud state when essential local reads fail. | Implemented | [Thermostat source selection](../../custom_components/mysa_local/thermostat.py), [local-read fallback regressions](../../tests/test_local_read_errors.py#L71), [routing regressions](../../tests/test_routing.py#L59). Local HomeKit reads have no independent sensor timestamp; remote-sensor arbitration is tracked in MGT-STATE-08. |
| <a id="mgt-state-02"></a>MGT-STATE-02 | Use cloud telemetry as fallback only when the thermostat is online and the measurement clock is fresh; make stale fallback values unavailable and recover on a fresh report. | Implemented | [Freshness policy](../../custom_components/mysa_local/cloud_coordinator.py), [climate selection](../../custom_components/mysa_local/thermostat.py), [freshness regressions](../../tests/test_telemetry_freshness.py#L74), [recovery regression](../../tests/test_telemetry_freshness.py#L101). Clocks skewed by more than 24 hours remain open in MGT-STATE-09. |
| <a id="mgt-state-03"></a>MGT-STATE-03 | Retain missing fields at their original observation age and let a successful independent source update without refreshing stale siblings. | Implemented | [Client per-field reconciliation](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/reconciliation.py), [coordinator acquisition](../../custom_components/mysa_local/cloud_coordinator.py), [standalone reconciliation regressions](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/cloud/test_reconciliation.py). Hardware timing remains separate in MGT-QUALITY-01/02. |
| <a id="mgt-state-04"></a>MGT-STATE-04 | Select each cloud field from valid reported observations using its own normalized source timestamp; reject invalid/future and desired-only values. | Implemented | [Client observation reconciliation](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/reconciliation.py), [timestamp/source regressions](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/cloud/test_reconciliation.py), [integration source regression](../../tests/test_cloud_completion.py#L61). A large but plausible clock skew still needs the explicit fallback in MGT-STATE-09. |
| <a id="mgt-state-05"></a>MGT-STATE-05 | Track HTTPS humidity freshness independently from temperature and use it only when its own cloud observation is usable. | Implemented | [Humidity property](../../custom_components/mysa_local/thermostat.py), [sensor entities](../../custom_components/mysa_local/sensor.py), [stale fallback regression](../../tests/test_telemetry_freshness.py#L159), [humidity entity regression](../../tests/test_features.py#L463). HomeKit humidity is not part of the observed Lite profile; MQTT precedence is tracked in MGT-STATE-11. |
| <a id="mgt-state-06"></a>MGT-STATE-06 | Select coherent paired limits and brightness from a single candidate source; do not mix a lone structured bound with an unrelated record bound. | Implemented | [Client pair selection](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/reconciliation.py), [source-pair regression](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/cloud/test_reconciliation.py), [setpoint precedence regressions](../../tests/test_setpoint_limits.py). |
| <a id="mgt-state-07"></a>MGT-STATE-07 | Derive HVAC action from fresh reported stages/state bits; return unknown on missing or contradictory evidence instead of inferring action from selected mode. | Implemented | [HVAC action selection](../../custom_components/mysa_local/thermostat.py), [synthetic HVAC activity regression](../../tests/test_new_cloud_models.py#L193). This path is app-derived and still needs matching HVAC hardware evidence in MGT-QUALITY-02. |
| <a id="mgt-state-08"></a>MGT-STATE-08 | Select the best applicable room-temperature source across local/cloud and any linked Mysa sensor, with explicit priority, freshness, and user-visible selection rules. | Partial | [Current local-over-cloud selection](../../custom_components/mysa_local/thermostat.py), [remote-temperature tracker](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/reference/protocol/cloud-state.md#remote-temperature-tracking), [new-model deferrals](../new-cloud-models.md#deferred-features). Current policy is healthy local HomeKit first, then fresh cloud telemetry; linked/remote sensor setup and preference/arbitration are unsupported. |
| <a id="mgt-state-09"></a>MGT-STATE-09 | Tolerate a device clock more than 24 hours ahead or behind using receipt-time-minus-five-minutes, with a per-device enabled default, diagnostics, and return to reported time after recovery. | Missing | [Current timestamp selection](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/observations.py), [freshness policy](../../custom_components/mysa_local/cloud_coordinator.py), [existing timestamp regression](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/cloud/test_reconciliation.py#L44). Existing code rejects some invalid/future clocks; the per-device setting, greater-than-24-hour receipt-time-minus-five-minute fallback, diagnostic provenance, and recovery behavior are not implemented. |
| <a id="mgt-state-10"></a>MGT-STATE-10 | Keep connection status separate from measurement freshness: online must not make old readings fresh, and stale telemetry must not hide otherwise connected cloud settings. | Implemented | [Coordinator status/freshness](../../custom_components/mysa_local/cloud_coordinator.py), [regressions](../../tests/test_telemetry_freshness.py#L121) and [settings availability regression](../../tests/test_telemetry_freshness.py#L159). |
| <a id="mgt-state-11"></a>MGT-STATE-11 | Prefer valid MQTT humidity and numeric heating duty cycle while connected and less than 30 seconds old by local receipt time; expire each field independently and fall back to usable HTTPS observations without deriving numeric duty from a relay boolean. | Implemented | [MQTT coordinator](../../custom_components/mysa_local/mqtt_coordinator.py), [source selection regressions](../../tests/test_mqtt_values.py), [per-field expiry and message validation regressions](../../tests/test_mqtt_coordinator.py), [two-Lite validation](../mqtt.md#hardware-validation-and-limits). Sensors expose source provenance. MQTT receipt-time freshness does not implement the HTTPS clock-skew policy in MGT-STATE-09. |

### COMMAND — routing, validation, and confirmation

| ID | Concrete requirement | Status | Linked code/tests and explicit remaining gaps |
| --- | --- | --- | --- |
| <a id="mgt-command-01"></a>MGT-COMMAND-01 | Route supported writes locally first when HomeKit is healthy; avoid a cloud write after a successful local command. | Implemented | [Command router](../../custom_components/mysa_local/command_router.py), [local-only write regression](../../tests/test_routing.py#L59). Some operations are intentionally cloud-only. |
| <a id="mgt-command-02"></a>MGT-COMMAND-02 | For an uncertain local write, read back before cloud fallback; do not replay a rejected or already-applied command through a second path. | Implemented | [Router uncertainty handling](../../custom_components/mysa_local/command_router.py), [timed-out local readback regressions](../../tests/test_routing.py#L68), [no duplicate after rejection](../../tests/test_routing.py#L120). Physical command effects still need hardware diagnosis in MGT-QUALITY-03. |
| <a id="mgt-command-03"></a>MGT-COMMAND-03 | Serialize commands per thermostat and reassert the latest user intent after an older timed-out local write settles. | Implemented | [Router ordering/reconciliation](../../custom_components/mysa_local/command_router.py), [late-write regressions](../../tests/test_write_ordering.py#L33), [simultaneous command regression](../../tests/test_write_ordering.py#L117). |
| <a id="mgt-command-04"></a>MGT-COMMAND-04 | Keep accepted, ambiguous, stored, reported, unchanged, confirmed, and expired command outcomes distinct; never publish an accepted request as device state. | Implemented | [Client pending-command model](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/reconciliation.py), [cloud completion regressions](../../tests/test_cloud_completion.py#L153), [storage-versus-physical confirmation regression](../../tests/test_cloud_completion.py#L180). |
| <a id="mgt-command-05"></a>MGT-COMMAND-05 | Bound cloud readback retries; do not resend an ambiguous write to another host or treat rate limiting as permission to replay. | Implemented | [Cloud fallback and retry policy](../../custom_components/mysa_local/cloud_coordinator.py), [bounded readback regressions](../../tests/test_cloud_completion.py#L328), [routing regressions](../../tests/test_routing.py). |
| <a id="mgt-command-06"></a>MGT-COMMAND-06 | Apply one capability-aware validation policy across climate commands, holds, schedules, and settings; validate every schedule event before mutating cloud state. | Partial | [Client setpoint rules](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/setpoints.py), [client command validator](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/validation.py), [thermostat rules and write boundaries](../../custom_components/mysa_local/thermostat.py), [hold and schedule rules](../../custom_components/mysa_local/schedule.py), [hold/schedule range regressions](../../tests/test_temperature_units.py#L572), [limit/offset regressions](../../tests/test_temperature_units.py#L659), [strict fakes](../../tests/common.py), [schedule malformed-input regression](../../tests/test_cloud_completion.py#L130). Every written temperature (climate, holds, each schedule event before any cloud call, limits, offset) goes through one `SetpointRules` per thermostat; the test fakes refuse off-step values. Remaining gap: a schedule event's mode is not checked against the modes the model advertises. |
| <a id="mgt-command-07"></a>MGT-COMMAND-07 | On newer models, expose only advertised modes and controls; reject missing capabilities, unsupported model operations, and out-of-range targets. | Implemented | [Capability validation](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/cloud/validation.py), [new-model entity/control regressions](../../tests/test_new_cloud_models.py#L228) and [validation regressions](../../tests/test_new_cloud_models.py#L301). Tests use synthetic app-derived fixtures; see MGT-QUALITY-02. |
| <a id="mgt-command-08"></a>MGT-COMMAND-08 | Treat Central HVAC heat/cool AUTO as one validated mode update with both targets, mode-specific bounds, and minimum deadband; reject partial pairs before sending. | Implemented | [Thermostat HVAC command validation](../../custom_components/mysa_local/thermostat.py), [HVAC command regressions](../../tests/test_new_cloud_models.py#L130). Hardware validation remains open. |
| <a id="mgt-command-09"></a>MGT-COMMAND-09 | Convert Fahrenheit-facing HA commands and display steps consistently while preserving valid Celsius wire precision. | Implemented | [Climate in the owner's unit](../../custom_components/mysa_local/climate.py), [unit display and messages](../../custom_components/mysa_local/temperature.py), [whole-°F round trip](../../tests/test_temperature_units.py#L239), [card bounds from limits](../../tests/test_temperature_units.py#L195), [display step regression](../../tests/test_temperature_units.py#L120), [unit switch](../../tests/test_temperature_units.py#L296), [taps with a 1 °C step](../../tests/test_temperature_units.py#L803). Fahrenheit owners get a native-°F climate entity with whole °F labels rounded halfway up like the Mysa app; values go to the rules unconverted by HA and are written on the thermostat's step, and a whole-°F card step always moves the setpoint, even with a 1 °C step. |
| <a id="mgt-command-10"></a>MGT-COMMAND-10 | Show and send AC fan/swing operations only when the discovered remote supports those exact commands; hide them when off or unsupported. | Implemented | [AC entity/control logic](../../custom_components/mysa_local/thermostat.py), [AC capability regressions](../../tests/test_ac.py#L146), [unsupported-model entity regression](../../tests/test_ac.py#L181), [remote command filtering](../../tests/test_ac.py#L214). |

### LIFECYCLE — setup, recovery, persistence, and shutdown

| ID | Concrete requirement | Status | Linked code/tests and explicit remaining gaps |
| --- | --- | --- | --- |
| <a id="mgt-lifecycle-01"></a>MGT-LIFECYCLE-01 | Share the HomeKit controller through HA runtime and stop it with the HA lifecycle. | Implemented | [HA HomeKit adapter](../../custom_components/mysa_local/homekit_adapter.py), [shared-controller lifecycle regression](../../tests/test_homekit.py#L14). |
| <a id="mgt-lifecycle-02"></a>MGT-LIFECYCLE-02 | Keep polling available when subscriptions fail; close local sessions and cancel refresh/reconciliation work on unload. | Implemented | [Local adapter lifecycle](../../custom_components/mysa_local/local_adapter.py), [subscription failure and removed-value regression](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/homekit/test_homekit_refresh.py#L143), [refresh cancellation regression](../../tests/test_homekit_refresh.py#L102), [pending-write unload regression](../../tests/test_write_ordering.py#L158). |
| <a id="mgt-lifecycle-03"></a>MGT-LIFECYCLE-03 | Mark the local path unavailable on failed/missing essential reads, but tolerate optional-field failures; an error notification cannot restore health by itself. | Implemented | [Read health policy](../../custom_components/mysa_local/local_adapter.py), [read error regressions](../../tests/test_local_read_errors.py#L90), [optional field regression](../../tests/test_local_read_errors.py#L109), [event health regression](../../tests/test_local_read_errors.py#L126). |
| <a id="mgt-lifecycle-04"></a>MGT-LIFECYCLE-04 | Refresh HomeKit characteristic addresses, supported modes, ranges, and subscriptions on configuration changes/reconnects, with bounded retry and stale-field removal. Consume the refresh in HA on reconnect and a 15-minute backstop, rerun capability discovery, and keep polling when subscriptions fail without duplicate listeners or refresh loops. | Implemented | [Refresh implementation](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/homekit/device.py), [refresh regressions](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/homekit/test_homekit_refresh.py#L48), [bounded retry regression](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/homekit/test_homekit_refresh.py#L95). |
| <a id="mgt-lifecycle-05"></a>MGT-LIFECYCLE-05 | After an offline local-only start, publish newly discovered capability entities once local recovery succeeds; remove listeners on unload and avoid duplicate entities on repeated recovery. | Implemented | [Entity discovery helper](../../custom_components/mysa_local/entity.py), [offline recovery regression](../../tests/test_homekit_refresh.py#L36). |
| <a id="mgt-lifecycle-06"></a>MGT-LIFECYCLE-06 | Persist an accepted HomeKit pairing before further accessory reads and attempt bounded key cleanup if persistence fails. | Implemented | [Pairing/session code](https://github.com/SokolskyNikita/mysa-client/blob/main/src/mysa_client/homekit/controller.py), [persist-before-read regression](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/homekit/test_homekit_protocol.py#L238), [storage-failure rollback regression](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/homekit/test_homekit_protocol.py#L264), [pairing failure regressions](https://github.com/SokolskyNikita/mysa-client/blob/main/tests/homekit/test_pairing_protocol_failures.py#L33). A failed rollback against an unreachable device remains a documented limitation. |
| <a id="mgt-lifecycle-07"></a>MGT-LIFECYCLE-07 | Preserve an interrupted HomeKit Device migration marker and retry without losing destination entities, entity IDs, or unrelated device metadata. Clear CONF_MIGRATE_FROM only after completion or when the source is already absent; cover failed unload, partial takeover, and retry. | Implemented | [Migration handler](../../custom_components/mysa_local/migration.py), [migration retry regressions](../../tests/test_migration.py#L46) and [partial takeover regression](../../tests/test_migration.py#L99). |
| <a id="mgt-lifecycle-08"></a>MGT-LIFECYCLE-08 | Journal schedule replacement/clear operations so failure, cancellation, shared attachments, app edits, and restart recovery do not lose unrelated schedules. | Implemented | [Schedule recovery implementation](../../custom_components/mysa_local/schedule.py), [recovery tests](../../tests/test_schedule_recovery.py#L246), [restart recovery](../../tests/test_schedule_recovery.py#L284), [shared schedule preservation](../../tests/test_schedule_recovery.py#L393). Extracting the journal into a smaller component is maintainability work only; no separate credit is counted while the safety behavior is covered. |
| <a id="mgt-lifecycle-09"></a>MGT-LIFECYCLE-09 | Start MQTT without blocking HA setup, retry failed connections, renew live reporting after reconnect and before stream expiry, and cancel background work and close the client on unload. | Implemented | [MQTT coordinator](../../custom_components/mysa_local/mqtt_coordinator.py), [startup, retry, renewal, quiet-stream refresh, and unload regressions](../../tests/test_mqtt_coordinator.py), [restart validation](../mqtt.md#hardware-validation-and-limits). Renewal requests do not extend field freshness; a quiet or disconnected session falls back per field. Long-term availability remains unverified. |

### WORKFLOW — account/device management and model scope

| ID | Concrete requirement | Status | Linked code/tests and explicit remaining gaps |
| --- | --- | --- | --- |
| <a id="mgt-workflow-01"></a>MGT-WORKFLOW-01 | Let the user add an already-enrolled account device and match local discovery to the correct cloud record without duplicating an existing device. | Implemented | [Account/device flow](../../custom_components/mysa_local/flows/thermostat.py), [configured-device discovery regression](../../tests/test_config_flow.py#L162), [subentry account flow regressions](../../tests/test_subentry_flow.py#L207). |
| <a id="mgt-workflow-02"></a>MGT-WORKFLOW-02 | Gate entity creation on real capability data; do not default to heating controls when capabilities are missing, and create supported entities after later capability recovery. | Implemented | [Entity factories](../../custom_components/mysa_local/entity.py), [missing-capability regression](../../tests/test_new_cloud_models.py#L228), [partial-capability regression](../../tests/test_new_cloud_models.py#L431), [local recovery regression](../../tests/test_homekit_refresh.py#L36). |
| <a id="mgt-workflow-03"></a>MGT-WORKFLOW-03 | Keep Climate Sensor read-only and prevent Central HVAC/Baseboard V3 from receiving legacy-only schedules, holds, heater configuration, and OTA entities. | Implemented | [Family-gated thermostat/entity behavior](../../custom_components/mysa_local/thermostat.py), [no-extras regression for all three newer families](../../tests/test_new_cloud_models.py#L52), [mixed account regression](../../tests/test_new_cloud_models.py#L332). |
| <a id="mgt-workflow-04"></a>MGT-WORKFLOW-04 | Import app-enrolled newer devices through cloud account setup, clearly mark their support experimental, and avoid asking them for HomeKit pairing. | Implemented | [New-model setup scope](../compatibility.md#experimental-models), [cloud-only setup regressions](../../tests/test_config_flow.py#L317), [experimental import and diagnostics regression](../../tests/test_new_cloud_models.py#L52). Hardware validation remains open in MGT-QUALITY-02. |
| <a id="mgt-workflow-05"></a>MGT-WORKFLOW-05 | Recover account membership and pairing conflicts through explicit repair/setup steps without silently deleting or claiming another device. | Implemented | [Repair flows](../../custom_components/mysa_local/repairs.py), [repair regressions](../../tests/test_repairs.py#L42), [cloud-only account repair](../../tests/test_repairs.py#L93), [claim/setup scope](../cloud-workflows.md#claiming-an-older-model). Never-owned device claim behavior remains unverified in the cloud workflow notes. |
| <a id="mgt-workflow-06"></a>MGT-WORKFLOW-06 | Manage newer-model initial provisioning and fleet ownership end to end, including credential transfer, claim/finalization, and update lifecycle. | Missing | [Current account import boundary](../cloud-workflows.md#baseboard-v3-central-hvac-and-climate-sensor), [new-model deferrals](../new-cloud-models.md#deferred-features). The HA workflow starts only after the user has completed setup/enrollment in Mysa's app; no matching credential-transfer or fleet finalization flow is implemented. |
| <a id="mgt-workflow-07"></a>MGT-WORKFLOW-07 | Make experimental/support status and operational limits discoverable in device information and diagnostics without leaking account/device identifiers. | Implemented | [Device model/support label](../../custom_components/mysa_local/thermostat.py), [diagnostic redaction](../../custom_components/mysa_local/diagnostics.py), [diagnostic regression](../../tests/test_new_cloud_models.py#L52), [redaction regression](../../tests/test_features.py#L359). |
| <a id="mgt-workflow-08"></a>MGT-WORKFLOW-08 | Remove a device with complete cleanup of its schedule attachments, shortcut actions, sensor links and group membership, preserving unrelated devices. | Partial | [Removal workflow](../cloud-workflows.md#deletion-and-re-addition), [account cleanup](../../custom_components/mysa_local/account.py#L107), [removal regression](../../tests/test_subentry_flow.py#L261). Schedule/shortcut cleanup is best effort and record deletion proceeds after a cleanup error; sensor-link/group cleanup and newer-model removal remain incomplete. |
| <a id="mgt-workflow-09"></a>MGT-WORKFLOW-09 | Offer default-on global and per-device MQTT settings gated by cloud sign-in; persist device choices, subscribe/request only configured account-owned enabled devices, and avoid a connection when all devices are excluded. | Implemented | [Account setup](../../custom_components/mysa_local/__init__.py), [device settings flow](../../custom_components/mysa_local/flows/thermostat.py), [allowlist and persistence regressions](../../tests/test_mqtt_setup.py), [device settings regressions](../../tests/test_subentry_flow.py), [live off/on validation](../mqtt.md#hardware-validation-and-limits). Disabling one device clears its MQTT readings and preserves other devices' MQTT participation. |

### QUALITY — validation, gaps, and evidence limits

| ID | Concrete requirement | Status | Linked code/tests and explicit remaining gaps |
| --- | --- | --- | --- |
| <a id="mgt-quality-01"></a>MGT-QUALITY-01 | On both observed Baseboard Lite devices, exercise local/cloud dual-source reads under healthy-local, local-unavailable, fresh-cloud, stale-cloud, and offline-cloud conditions; verify diagnostics identify the selected source and cloud observations remain available while HomeKit is active. | Partial | [Current hardware limits](progress.md#research-and-hardware-limits), [telemetry regressions](../../tests/test_telemetry_freshness.py). Two Lite devices have been observed, but this condition matrix and its evidence log are incomplete. Command application discrepancy is tracked separately in MGT-QUALITY-03. |
| <a id="mgt-quality-02"></a>MGT-QUALITY-02 | Validate each remaining supported profile on matching hardware: non-Lite Baseboard generations, In-floor, Mini-Split AC, Baseboard V3, Central HVAC, and Climate Sensor. Confirm only applicable advertised controls appear, compare state and reversible writes with the Mysa app/device, and record model/firmware-specific exceptions. | Partial | [Current hardware limits](progress.md#research-and-hardware-limits), [newer-model evidence and test limits](../new-cloud-models.md#evidence-and-automated-tests), [synthetic newer-model regressions](../../tests/test_new_cloud_models.py). The maintainer-tested Lite profile does not cover these models. Community reports cover parts of some: Baseboard V1 pairing ([#26](https://github.com/SokolskyNikita/mysa-homeassistant/issues/26)), V3 import and readings ([#30](https://github.com/SokolskyNikita/mysa-homeassistant/issues/30)), and In-Floor and Baseboard V2 °F setpoints ([#32](https://github.com/SokolskyNikita/mysa-homeassistant/issues/32)). No report covers Mini-Split AC, Central HVAC or Climate Sensor, or HA-initiated writes on V3; newer-model fixtures are app-derived, not hardware captures. Keep newer-model support marked experimental until its applicable device checks pass. |
| <a id="mgt-quality-03"></a>MGT-QUALITY-03 | Explain and resolve the observed case where one Lite accepted cloud setpoint/OFF commands without a confirmed local change while another applied them. | Partial | [Confirmation regression](../../tests/test_cloud_completion.py#L180). The cause and any reliable recovery procedure remain unknown; determine whether this is device/firmware behavior, cloud acceptance semantics, or a timing/recovery issue. |
| <a id="mgt-quality-04"></a>MGT-QUALITY-04 | Verify an offered firmware release through trigger, status, installation, and installed-version transition on hardware. | Partial | [Trigger implementation](../../custom_components/mysa_local/cloud_coordinator.py), [opt-in firmware regression](../../tests/test_features.py#L388). The request path and user opt-in behavior are covered; no available release has been installed for end-to-end validation. |
| <a id="mgt-quality-05"></a>MGT-QUALITY-05 | Calculate daily runtime/derived energy across spring-forward and fall-back transitions using elapsed UTC time while keeping local calendar-day boundaries. | Implemented | [Runtime aggregation](../../custom_components/mysa_local/thermostat.py), [fall-back regression](../../tests/test_release_1_0.py#L73), [spring-forward regression](../../tests/test_release_1_0.py#L130), [local-midnight regression](../../tests/test_release_1_0.py#L88), [current runtime regression](../../tests/test_features.py#L166). A heating cycle is measured in UTC and the day still starts at local midnight; energy is runtime times the configured wattage, so it follows. Simulated clock only. |
| <a id="mgt-quality-06"></a>MGT-QUALITY-06 | Expose enough source/age/request/command diagnostics to explain selected data and failures while redacting credentials and household identifiers. | Implemented | [Cloud diagnostics](../../custom_components/mysa_local/diagnostics.py), [source diagnostics regression](../../tests/test_cloud_completion.py#L62), [redaction regression](../../tests/test_features.py#L359). This supports investigation; it does not imply that all bugs are known or absent. |

## Research and hardware limits

The recovered Android app comparison (3.54.1 versus 4.20.1) identifies extended
physical lock modes, `/ac/remote-match/`, `/mysa-legacy/{device}/ac-sync`, and IR
setup/delivery workflows. Their raw route inventory is in client
[API-SETUP-09](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/api-coverage.md#api-setup-09)
and [API-WRITE-19](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/api-coverage.md#api-write-19).
These are known feature gaps, not validated payload contracts. A route name does
not establish a working PIN or remote-setup method.

The strongest live evidence remains two Baseboard Lites (`BB-V2-0-L`, firmware
`3.17.5.13`) observed October 10–12. Selected local/cloud controls and schedule
workflows were exercised. Cloud setpoint/mode application differed between the
devices, and no offered firmware release was installed during these checks.

Community reports since 0.8.4 add limited evidence for other models. The
per-model record that users read is [model compatibility](../compatibility.md);
update it together with this list:

- Baseboard V1 (`BB-V1-0`, `BB-V1-1`, firmware 3.17.5.11): unpaired units
  advertise their hostname, which 0.9.0 discovers. Some reboot during
  pair-setup; one reporter paired after a full reset with Wi-Fi temporarily
  2.4 GHz-only ([#26](https://github.com/SokolskyNikita/mysa-homeassistant/issues/26)).
- Baseboard V3 (`BB-V3-0`, firmware 5.1.15): cloud import, readings and
  app-to-HA setpoint readback matched the Mysa app; HA-initiated writes were not
  tested ([#30](https://github.com/SokolskyNikita/mysa-homeassistant/issues/30)).
- In-Floor (`INF-V1-0`, firmware 3.17.6.5): mode changes worked locally, and °F
  setpoints worked once rounded to the step ([#32](https://github.com/SokolskyNikita/mysa-homeassistant/issues/32)).
- Baseboard V2: two owners reported the same °F rejection before rounding, and
  one confirmed on 2026-11-15 that setpoints work after updating
  ([#32](https://github.com/SokolskyNikita/mysa-homeassistant/issues/32)).
  Another owner, model not stated, confirmed that 0.9.0 fixed the same
  rejection on a local-only setup
  ([#33](https://github.com/SokolskyNikita/mysa-homeassistant/issues/33)).

AC, In-floor and other baseboard variants still need full hardware checks. V3,
Central HVAC and Climate Sensor support is experimental, with app-derived
mappings and synthetic fixtures. Newer credential transfer, fleet OTA and Matter
also lack matching hardware validation. HomeKit metadata changes and migration failures remain simulated.

<a id="newer-model-evidence"></a>**Newer-model evidence.** API field provenance and the inspected Android app bundle are documented in the
client's [evidence notes](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/reference/protocol/new-cloud-models.md#evidence-and-limits).
The HA repository's [fixtures](../../tests/fixtures/app_4201_new_models.json)
contain **synthetic test scenarios**, not captured device responses. Tests in
[`test_new_cloud_models.py`](../../tests/test_new_cloud_models.py) exercise
account imports, model-specific entities, mixed accounts with a Lite, reload,
capability failures, mode and range validation, native fan commands, source
freshness, cloud errors, delayed confirmation and diagnostics. These establish
integration behavior against documented shapes; they cannot establish actual
device application, backend permissions, or the exact capabilities returned
by a particular firmware.

## Outside the inventories

Product exclusions and transport boundaries are maintained in [feature scope](../cloud-scope.md).
The [client API inventory](https://github.com/SokolskyNikita/mysa-client/blob/main/docs/api-coverage.md)
separately owns raw API scope. A generic “no bugs” item or a count of passed tests
is not a management requirement; rows need bounded criteria and evidence.

## Keeping the map current

Update the management row and its code/test evidence together. Preserve MGT-*
identifiers when scope or status changes; add a new stable ID for a new
acceptance criterion. Keep API method support separate from orchestration and
validation. Run `python3 tools/update_api_progress.py` to regenerate the HA
summary and map, then run it with `--check` and `python3 tools/check_docs.py`.
The generator reads only this repository and does not contact a thermostat.

### Baseline history

- **2026-10-12, initial:** one aggregate feature-group score mixed protocol methods with integration behavior.
- **2026-10-12, revised:** split the raw API inventory into the standalone
  client repository and kept HA acceptance criteria here. The maps have
  independent denominators; their scores are not comparable to the earlier
  aggregate. This is a documentation change.
- **2026-10-12, MQTT release:** updated the baseline to 0.6.0 and added three
  implemented MQTT acceptance rows for source selection, lifecycle, and user
  settings. The management score is now 35/45 (77.8%), up from 32/42 (76.2%).
  Existing hardware, command-application, and HTTPS clock-skew gaps remain open.
- **2026-11-15, 0.9.0 review:** MGT-QUALITY-02 moved from Missing to Partial
  on community hardware reports (#26, #30, #32). The score stays 35/45 (77.8%).
- **2026-11-15, 0.9.1 review:** MGT-COMMAND-09 stays Implemented. The climate
  entity and the setpoint limits keep whole °F; hold and schedule temperatures
  and the temperature offset are °C again on every unit system (#48).
- **2026-11-15, 0.9.2 review:** no status changes. The integration moved to
  mysa-client 0.4.0; a Mini-Split AC's heat/cool target is written to the auto
  section (app-derived, untested on hardware), and four diagnostic sensors were
  added for values confirmed on a Baseboard Lite.
- **2026-12-15, 0.9.3 review:** no status changes. A fix for Home Assistant
  2026.12 (#60); the tests now run on 2026.12.2.
- **2026-12-15, 1.0.0 review:** MGT-QUALITY-05 moved from Partial to
  Implemented (runtime across a clock change). The integration moved to
  mysa-client 0.6.0. Every flow error path now has a test, and CI fails under
  96% coverage. A mode change followed by a setpoint was applied every time on
  a Baseboard Lite over HomeKit (20 of 20) and through the cloud (24 of 24),
  which did not reproduce the loss another project measured on Baseboard V2
  units; MGT-QUALITY-03 stays Partial.
