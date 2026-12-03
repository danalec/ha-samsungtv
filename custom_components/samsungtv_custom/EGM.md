# samsungtv_custom

## Overview

The Home Assistant integration that controls one Samsung TV per config entry. It is the `samsungtv` integration from
`home-assistant/core`, ported to the `samsungtv_custom` domain and extended in three places: a bridge that selects
between the legacy, websocket and encrypted PIN transports; key chaining in `media_player.async_play_media`; and
wake-on-LAN in `SamsungTVEntity.async_turn_on`.

State flows in one direction. `__init__.async_setup_entry` creates the bridge, stores it on a
`SamsungTVDataUpdateCoordinator` and assigns that coordinator to `entry.runtime_data`. Every entity reads
`entry.runtime_data` and calls `coordinator.bridge`; no platform opens the TV control socket, and no second polling path
exists. `SCAN_INTERVAL` is 10 seconds.

`manifest.json` declares `config_flow: true`, `dependencies: ["ssdp"]`, `integration_type: device`,
`iot_class: local_push`, `quality_scale: silver`, five requirements, and the DHCP/SSDP/zeroconf matchers that drive
discovery. `quality_scale.yaml` records the rule-by-rule statuses that sit behind that level, including the four test
rules marked `todo`.

## Interface

| Module | Public interface |
| --- | --- |
| `const.py` | `DOMAIN`, `LOGGER`, `CONF_*` entry keys, `METHOD_LEGACY` / `METHOD_WEBSOCKET` / `METHOD_ENCRYPTED_WEBSOCKET`, `RESULT_*`, `SUCCESSFUL_RESULTS`, `LEGACY_PORT` 55000, `ENCRYPTED_WEBSOCKET_PORT` 8000, `WEBSOCKET_NO_SSL_PORT` 8001, `WEBSOCKET_SSL_PORT` 8002, `WEBSOCKET_PORTS`, `TIMEOUT_REQUEST` 31, `TIMEOUT_WEBSOCKET` 5, `ENTRY_RELOAD_COOLDOWN` 5, the two UPNP service strings |
| `__init__.py` | `PLATFORMS`, `async_setup_entry`, `async_unload_entry`, `async_migrate_entry`, `DebouncedEntryReloader` |
| `bridge.py` | `SamsungTVBridge.get_bridge`, `SamsungTVLegacyBridge`, `SamsungTVWSBaseBridge`, `SamsungTVWSBridge`, `SamsungTVEncryptedBridge`, `async_get_device_info`, `mac_from_device_info`, `model_requires_encryption`, `model_may_require_encryption`, `is_auth_error_message`, `parse_sources`, `parse_installed_apps` |
| `coordinator.py` | `SCAN_INTERVAL`, `SamsungTVConfigEntry` (`ConfigEntry[SamsungTVDataUpdateCoordinator]`), `SamsungTVDataUpdateCoordinator` |
| `entity.py` | `SamsungTVEntity`, `is_valid_mac`, `MAC_RE` |
| `media_player.py` | `SamsungTVDevice`, `keychain_delay`, `_covers_static_source`, `MEDIA_TYPE_KEY`, `SOURCES`, `SUPPORT_SAMSUNGTV`, `KEYPRESS_MIN_DELAY` 0.2, `KEYPRESS_MAX_DELAY` 2.0, `KEYPRESS_DEFAULT_DELAY` 0.5, `PARALLEL_UPDATES` 0 |
| `remote.py` | `SamsungTVRemote`, `PARALLEL_UPDATES` 0 |
| `config_flow.py` | `SamsungTVConfigFlow` (`VERSION` 2, `MINOR_VERSION` 2), `DATA_SCHEMA` |
| `device_trigger.py` | `TRIGGER_TYPES`, `async_validate_trigger_config`, `async_get_triggers`, `async_attach_trigger` |
| `trigger.py` | `TRIGGERS`, `async_validate_trigger_config`, `async_attach_trigger` |
| `helpers.py` | `async_get_device_entry_by_device_id`, `async_get_device_id_from_entity_id`, `async_get_client_by_device_entry` (all `@callback`) |
| `diagnostics.py` | `async_get_config_entry_diagnostics`, `TO_REDACT` |
| `strings.json`, `translations/en.json`, `translations/pt-BR.json` | UI text; `strings.json` is the source of truth |
| `triggers/` | the pluggable turn-on trigger - see [./triggers/EGM.md](./triggers/EGM.md) |

Bridge surface, in the order an entry uses it:

- `SamsungTVBridge.get_bridge(hass, method, host, port=None, entry_data=None)` returns a `SamsungTVLegacyBridge` when `method == "legacy"` or `port == 55000`, a `SamsungTVEncryptedBridge` when `method == "encrypted"` or `port == 8000`, and a `SamsungTVWSBridge` otherwise.
- Abstract: `async_try_connect() -> str`, `async_is_on() -> bool`, `async_send_keys(list[str])`, `async_device_info()`, `_async_send_power_off()`, `async_close_remote()`.
- Overridable: `async_request_app_list()`, `async_request_sources()`, `async_select_source(source_id)`. The two list requesters notify an empty mapping in the base; `async_select_source` raises `NotImplementedError` there, and only `SamsungTVWSBridge` implements it, sending `ed.setSource`. Only that bridge sends `ed.installedApp.get` and `ed.sourcesChanged`.
- Registration: `register_reauth_callback`, `register_update_config_entry_callback`, `register_app_list_callback`, `register_sources_callback` - one slot each, last writer wins.
- `power_off_in_progress` is a property over `_end_of_power_off`, set to now plus `DEFAULT_SCAN_INTERVAL + 5s` by `async_power_off()`.
- `async_get_device_info(hass, host) -> (result, port, method, info)` tries ports 8002 then 8001, escalates to the encrypted port 8000 when the model needs it, and finally tries legacy 55000.

Entity surface: `SamsungTVEntity` provides `DeviceInfo`, `unique_id` (`entry.unique_id or entry.entry_id`), `available`,
`async_turn_on` and `async_turn_off`. `SamsungTVDevice` and `SamsungTVRemote` subclass it and must not be constructed
directly - `async_setup_entry` in each platform does that from `entry.runtime_data`.

## Invariants

- `entry.runtime_data` is always the coordinator. Entities read `coordinator.bridge` (exposed as `SamsungTVEntity._bridge`) and `coordinator.is_on`; they never instantiate a bridge.
- `PARALLEL_UPDATES = 0` in both platforms: entities must not run their own concurrent updates, the coordinator is the only updater.
- `SamsungTVDataUpdateCoordinator._async_update_data` returns early when `bridge.auth_failed`, forces `is_on = False` while `power_off_in_progress`, otherwise asks `bridge.async_is_on()`, and then awaits `async_extra_update` when one is installed. `SamsungTVDevice` installs it in `async_added_to_hass` and clears it in `async_will_remove_from_hass`.
- `_async_send_keys(keys)` in `SamsungTVDevice` is the only outbound key path besides the remote entity, and it drops every key while `power_off_in_progress` unless the first key is `KEY_POWEROFF`.
- `async_play_media` routes by media type: `"send_key"` goes to `_async_send_key_chain`, `MediaType.APP` to `_async_launch_app`, `MediaType.CHANNEL` to `KEY_<digit>` keys plus `KEY_ENTER` after `cv.positive_int` validation, anything else logs and returns.
- Key chain grammar: `+`-separated segments. A segment whose body after stripping `+`/`-` is digits is a delay in milliseconds; any other non-empty segment is a key. Two consecutive keys get `KEYPRESS_DEFAULT_DELAY` between them. `keychain_delay` clamps to 0.2-2.0 s, treats an unconvertible digit run (superscripts, circled digits, more than 6 digits, or over CPython's `int()` limit) as the maximum delay, and never raises.
- `async_select_source` order is fixed: a name in the TV's reported input map switches by id, then a name in the app list launches the app, then `SOURCES` (`TV`, `HDMI`) falls back to a key, otherwise `source_unsupported` is raised.
- The source list is `TV`, `HDMI`, minus any static name the reported inputs already cover through `_covers_static_source` - the exact name, or a numbered variant such as `HDMI 1` or `HDMI1`. A name that only shares the prefix, such as `TV Plus`, does not drop the static entry, because that entry is still the only key fallback for its input. The reported inputs are then appended, followed by apps whose name is not already listed.
- App and input lists are requested once, each behind a 3-second timeout. On timeout the corresponding `asyncio.Event` is set anyway, so no retry happens and the entity keeps its static sources.
- `parse_sources` accepts both envelope shapes (event outside or inside `data`) and `parse_installed_apps` accepts only `data.data` as a list. Both return `{}` for anything unrecognised and neither may raise: they run inside the websocket receive loop, where an exception ends the receive task permanently while `is_alive()` keeps reporting `True`.
- `is_auth_error_message` matches `no authorized`, `not authorized` and `unauthorized` case-insensitively, but returns `False` for any message naming `ms.remote.control`, because that wording is about the protocol and must reach the encrypted-PIN path instead of re-authentication.
- `model_requires_encryption` is `len(model) > 4 and model[4] in ("H", "J")`; `model_may_require_encryption` is `model[4] == "K"` and is only ever a fallback after websocket pairing failed to connect.
- `is_valid_mac` requires six hex bytes with one consistent separator style (none, `:`, or `-`), matched with `\Z` so a trailing newline cannot produce a malformed magic packet.
- `SamsungTVDevice.supported_features`, in `media_player.py`, is dynamic and only advertises `TURN_ON` when a turn-on trigger is attached or the MAC is valid; `_attr_supported_features` itself never carries it. The property is kept apart from the static flags because triggers are not yet registered during initialisation, which is why `scripts/verify_power.py` loads it with `class_name="SamsungTVDevice"`.
- `async_turn_on` sends the magic packet first when the MAC is valid, then runs the attached automation if there is one and returns, then returns if a packet went out, and only then raises `service_unsupported`.
- `available` is `False` when the coordinator reports itself unavailable or `bridge.auth_failed` is set, and otherwise requires `coordinator.is_on`, an attached turn-on action, a MAC, or `power_off_in_progress`. The coordinator half means a failed poll hides the entity even while `is_on` is still `True`.
- The legacy bridge never reports device info (it returns `None`) and the legacy protocol has no emit channel, so legacy and encrypted entries fall back to key codes for inputs and apps.
- `SamsungTVWSBridge._async_get_remote_under_lock` sets `auth_failed` and notifies reauthentication on `UnauthorizedError`, and notifies `CONF_TOKEN` whenever the TV rotates the token. The `ms.error` branch raises the same flag for a refused token.
- `SamsungTVEncryptedBridge` picks `KEY_POWEROFF` for models in `{"H6400", "H6410"}`, `KEY_POWER` for `{"JU6400", "JU641D"}`, and sends both for any other model, logging that warning once per bridge.
- The config flow order is: `user` (host) -> `pairing`, or `encrypted_pairing` when the selected method is encrypted; discovery enters through `ssdp`, `dhcp` or `zeroconf` and passes through `confirm`. `pairing` aborts on anything but `success`/`auth_missing`, and falls back to the PIN flow for a K-series model that answered `cannot_connect`. `encrypted_pairing` and `reauth_confirm_encrypted` require both a token and a `session_id` before creating or updating the entry.
- `async_migrate_entry` deletes the device and entity registry entries for a version 1 entry and moves the entry to version 2, minor version 2. The MAC cleanup between 2.0 and 2.2 is intentionally a no-op.
- `diagnostics.async_get_config_entry_diagnostics` redacts `token` and `session_id` inside `entry.as_dict()`, and returns `bridge.async_device_info()` under `device_info` without redaction.
- `strings.json` is authoritative: every key must exist in every file under `translations/`, every value must be a non-empty string, and no value may contain a `[%key:...%]` placeholder.
- `api/` exists but is empty and holds no code. Do not assume a client implementation lives there.

## Side Effects

- Opens TCP sockets to the TV on 55000, 8001, 8002 or 8000, plus an HTTP REST call on 8001/8002 for device info and power state.
- Runs `getmac.get_mac_address` in an executor job when neither the entry nor the device info yields a MAC.
- Sends a magic packet through `wakeonlan` from an executor job on every `async_turn_on` with a valid MAC.
- Creates a UPnP notify server (`AiohttpNotifyServer`) on a local address and subscribes to DMR services when the entry carries a RenderingControl SSDP location. When the TV reports off it only unsubscribes the DMR services and returns, so the notify server keeps listening; it is stopped solely from `_async_shutdown_dmr`, on entity removal.
- Rewrites the config entry: MAC, model, SSDP locations, token, method/port switch to encrypted. The `session_id` is written by the config flow, not the bridge.
- Starts a reauthentication flow from the receive loop on a refused token, and triggers a debounced reload (5-second cooldown, skipped when the change is only the token) on any entry update.
- Registers one `EVENT_HOMEASSISTANT_STOP` listener and one unload callback that close the bridge.
- Writes Home Assistant state (`async_write_ha_state`) from the input-source callback, because the TV can answer after the entity was added.

## Verification

- Byte-compile: `python -m compileall -q custom_components/samsungtv_custom`
- Lint: `ruff check custom_components/samsungtv_custom scripts`
- Pure logic: `python scripts/verify_apps.py`, `python scripts/verify_keychain.py`, `python scripts/verify_imports.py`, `python scripts/verify_strings.py`, `python scripts/verify_protocol.py`, `python scripts/verify_power.py`, `python scripts/verify_sources.py`
- Manual: install into a Home Assistant instance, add the entry from the UI, and confirm `media_player` and `remote` appear; a 2021+ TV must settle on the `encrypted` method on port 8000, and `KEY_SOURCES+500+KEY_ENTER` must open the source menu.
