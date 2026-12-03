# ha-samsungtv Blueprint

## System Overview

This repository ships one Home Assistant custom integration, `samsungtv_custom`, which controls Samsung TVs over three
transports and exposes each TV as a `media_player` plus a `remote`. It is distributed through HACS and is a fork of
`home-assistant/core`'s `samsungtv` integration, adapted to its own domain and extended with key chaining, direct input
switching and wake-on-LAN.

The system has four layers, and each one only talks downwards:

| Layer | Location | Responsibility |
| --- | --- | --- |
| Entry lifecycle | `custom_components/samsungtv_custom/__init__.py` | create the bridge, register the reauth and config-update callbacks, refresh SSDP locations, own the coordinator |
| Protocol | `custom_components/samsungtv_custom/bridge.py` | `legacy` (55000), `websocket` (8002/8001), `encrypted` (8000); key sending, power state, event parsing |
| State | `custom_components/samsungtv_custom/coordinator.py` | one `DataUpdateCoordinator`, 10-second `SCAN_INTERVAL`, `is_on` |
| Presentation | `custom_components/samsungtv_custom/media_player.py`, `remote.py` | entities read `coordinator.is_on` and call the bridge; they never open the TV control socket, though the media player binds a UPnP notify server and the base entity sends a UDP magic packet |

Home Assistant is not a dependency of this tree, so eight standalone scripts verify the pure logic without installing
it: five extract functions from the shipped modules with `ast` and drive them against stubs, `verify_imports.py` walks
the relative import graph, and `verify_strings.py` and `verify_repo.py` check the translation payload and repository
hygiene. There is no `pytest-homeassistant` suite, which is why `manifest.json` declares `quality_scale: silver` and
`quality_scale.yaml` records the rule-by-rule status behind that level.

## Subdirectories & System Boundaries

- custom_components: [./custom_components/EGM.md](./custom_components/EGM.md) - the integration package: entry setup, bridge, coordinator, both entities, config flow, device triggers, diagnostics, translations.
- scripts: [./scripts/EGM.md](./scripts/EGM.md) - eight verification scripts that stand in for a test suite: five drive functions extracted with `ast`, three check imports, translations and repository hygiene.
- docs: reference markdown only (`App_ids.md`, `Key_chaining.md`, `Key_codes.md`); no code, no contract.
- .github/workflows: CI only - `hassfest.yaml` and `verify.yaml`; no code, no contract.

## Global Invariants

- The config-entry domain is `samsungtv_custom` and is declared once, as `DOMAIN` in `const.py`. No other module may spell it.
- `hacs.json` is the only declaration of the minimum Home Assistant version. `const.py` deliberately holds no constant for it, because nothing would read one.
- The Python floor is not declarative. `bridge.py` uses PEP 649 lazy annotations and PEP 758 (`except A, B:` without parentheses), so an interpreter below 3.14 fails at *parse* time; `ruff.toml` targets `py314` for the same reason. Nothing in the tree enforces a 3.14.2 minimum - that figure appears only in `README.md` and `AGENTS.md`, while `hacs.json` declares the Home Assistant floor (currently `2026.11.0`) and no Python version at all.
- Ten modules are kept byte-identical to `home-assistant/core`: `__init__.py`, `config_flow.py`, `coordinator.py`, `device_trigger.py`, `diagnostics.py`, `helpers.py`, `remote.py`, `trigger.py`, and both files under `triggers/`. Re-diff against upstream before touching one, and never reformat an untouched upstream file to satisfy a local preference. Nothing in this tree records the upstream commit, so the convention cannot be checked from here.
- Four modules carry local divergence. `bridge.py`, `entity.py` and `media_player.py` each say so in a docstring or a comment; `const.py` carries no marker, only the domain value.
- Every user-visible string is a literal in `strings.json`. Core's `[%key:component::...%]` and `[%key:common::...%]` references do not resolve outside core, so they must never appear in a shipped value.
- `MediaPlayerEntityFeature` only. The removed `SUPPORT_*` constants must not reappear.
- The TV token is obtained by the config flow and stored by Home Assistant under the config directory. No token file, `.env` or credential belongs in the tree.
- No `.pyc` is tracked, and every tracked text file ends with a newline. Tracked text files are CRLF in the worktree; `.gitattributes` normalises to LF in the index.
- TV control ports are LAN-only. No code may bind or proxy them to the public internet.

## Global Side Effects

- Outbound LAN traffic: `samsungctl`/`samsungtvws` sockets to the TV, a `getmac` ARP lookup in an executor job, `wakeonlan` magic packets, and UPnP/DLNA (SSDP discovery, DMR event subscriptions, an inbound notify server on a local ephemeral port).
- Config-entry mutation: `async_setup_entry` writes back a discovered MAC, model and SSDP locations; the bridge writes back a rotated token or a switch to the `encrypted` method, and the config flow writes the `session_id` when it creates or re-pairs an entry.
- Registry mutation: `async_migrate_entry` clears the device and entity registry entries for a version 1 entry.
- Home Assistant bus and scheduler: one `EVENT_HOMEASSISTANT_STOP` listener per entry closes the bridge, and a config-entry update - never a coordinator poll - schedules a reload after a 5-second debounce, skipped when only the token changed.

## System Verification

- Byte-compile: `python -m compileall -q custom_components/samsungtv_custom`
- Lint: `ruff check custom_components/samsungtv_custom scripts` (config `ruff.toml`, ruff >= 0.16.10; `uvx ruff@0.16.10 check ...` needs no install; CI adds `--no-cache`)
- Pure logic, all eight: `python scripts/verify_apps.py`, `python scripts/verify_keychain.py`, `python scripts/verify_imports.py`, `python scripts/verify_strings.py`, `python scripts/verify_protocol.py`, `python scripts/verify_power.py`, `python scripts/verify_sources.py`, `python scripts/verify_repo.py` - each resolves its own paths, so the caller's working directory does not matter
- Manifest and translations as CI validates them: `docker run --rm -v "${PWD}:/github/workspace" ghcr.io/home-assistant/hassfest`
