# triggers

## Overview

The pluggable turn-on trigger for this integration: the device automation that lets an automation call
`media_player.turn_on` on the TV and have a user-attached action run. This package holds the implementation;
`../device_trigger.py` registers it for the automation UI and `../trigger.py` dispatches the `samsungtv_custom.turn_on`
platform to it.

`__init__.py` holds only a module docstring. The package exists so `..triggers.turn_on` is importable as a submodule,
which `../entity.py` and `../device_trigger.py` both do.

## Interface

- `PLATFORM_TYPE` - `samsungtv_custom.turn_on`, derived from the module name (`f"{DOMAIN}.{__name__.rsplit('.', maxsplit=1)[-1]}"`). The derivation is not enough on its own: `../trigger.py` keys `TRIGGERS` on the literal `"turn_on"`, so renaming this module changes the platform id and also makes `_get_trigger_platform` raise `ValueError`.
- `TRIGGER_TYPE_TURN_ON` - `"turn_on"`.
- `TRIGGER_SCHEMA` - `TRIGGER_BASE_SCHEMA` requiring `platform` to be `PLATFORM_TYPE`, with optional `device_id` (coerced to a list) and optional `entity_ids`, then `AtLeastOne(ATTR_ENTITY_ID, ATTR_DEVICE_ID)`.
- `async_get_turn_on_trigger(device_id) -> dict[str, str]` - the payload used both to identify the trigger and to build the reference the entity attaches to.
- `async_attach_trigger(hass, config, action, trigger_info, *, platform_type=PLATFORM_TYPE) -> CALLBACK_TYPE | None` - resolves the referenced devices, attaches a `PluggableAction` trigger per device, and returns a callback that unsubscribes all of them.

## Invariants

- A trigger must reference at least one device or entity; the schema rejects a trigger with neither.
- Entity ids are resolved to device ids through `..helpers.async_get_device_id_from_entity_id`, which raises `ValueError` for an entity that is not from this integration. Device ids are resolved through `async_get_device_entry_by_device_id`, which also raises `ValueError`.
- Every attached trigger is built by `async_get_turn_on_trigger(device_id)`, so the payload the entity registers (`SamsungTVEntity._turn_on_action.async_register`) and the payload an automation attaches must stay identical. Changing the shape in one place silently breaks the other.
- `async_attach_trigger` returns a callable that unsubscribes and then clears its list. It is returned to Home Assistant's automation teardown, not handed to `async_on_remove`; the only `async_on_remove` in this chain is the entity registering its own `PluggableAction`.
- Nothing in this package sends a command to the TV. A trigger firing means the entity's own `async_turn_on` ran; wake-on-LAN and the key path are the entity's business, not the trigger's.

## Side Effects

- Registers and releases `PluggableAction` trigger listeners on the Home Assistant event loop at automation setup and teardown.
- Reads the device registry. No network, no disk, no state write.

## Verification

- Byte-compile: `python -m compileall -q custom_components/samsungtv_custom`
- Lint: `ruff check custom_components/samsungtv_custom scripts`
- Turn-on behaviour, including the automation branch: `python scripts/verify_power.py`
- Schema shape as Hassfest reads it: `docker run --rm -v "${PWD}:/github/workspace" ghcr.io/home-assistant/hassfest`
