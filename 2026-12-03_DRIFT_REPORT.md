# EGM Drift Report - 2026-12-03

Scope: the five `EGM.md` contracts written for this repository (`EGM.md`, `custom_components/EGM.md`,
`custom_components/samsungtv_custom/EGM.md`, `custom_components/samsungtv_custom/triggers/EGM.md`, `scripts/EGM.md`),
audited against the working tree. Files on disk are authoritative: the tree carries uncommitted changes from a parallel
session, and `git HEAD` was never used as the reference.

Method: three independent read-only audits, one per document group, each with a fresh context and no access to the
author's reasoning. Every finding was then re-checked against the source before being applied to a contract.

Status key: **FIXED** means the contract was corrected and re-verified; **OPEN** means the finding is current behaviour
of the code rather than a documentation error; **UNVERIFIABLE** means the claim cannot be checked from this tree.

## EGM.md

- **FIXED** - "the bridge writes back ... the `session_id`": the bridge notifies only a rotated token (`bridge.py:873`) and the method/port switch (`bridge.py:910`-`915`). The `session_id` is written by the config flow when an entry is created or re-paired (`config_flow.py:384`, `config_flow.py:678`) and only read back by the encrypted bridge (`bridge.py:965`).
- **FIXED** - "Four modules carry local divergence, each marked in the source except one": `media_player.py:87` and `:110` both say "not upstream", and `const.py` has no marker at all. Markers exist in `bridge.py:186`, `:881`, `:917`, `entity.py:92` and `media_player.py:87`, `:110`, so three modules are marked and one is not.
- **FIXED** - "eight standalone scripts that read the shipped modules with `ast` and execute the real functions": only five do that. `verify_imports.py` parses with `ast` and compiles nothing, `verify_strings.py` reads JSON, `verify_repo.py` reads `git ls-files` and bytes.
- **FIXED** - "entities ... never open a socket": the media player binds an `AiohttpNotifyServer` and fetches UPnP descriptions (`media_player.py:306`-`368`), and the base entity sends a UDP magic packet (`entity.py:102`). The contract now says the entities never open the TV *control* socket.
- **FIXED** - "`quality_scale.yaml` declares silver rather than gold": the level is declared in `manifest.json:38` (`"quality_scale": "silver"`). `quality_scale.yaml` holds per-rule statuses and a comment, and contains no level key.
- **FIXED** - "a 5-second debounced reload runs after a data update": the reloader is a config-entry update listener (`__init__.py:158`), so coordinator polls never schedule it, and a token-only change returns without scheduling anything (`__init__.py:74`-`82`).
- **FIXED** - "an interpreter below 3.14.2 fails at *parse* time": the parse gate is 3.14.0, the version that accepts PEP 649 and PEP 758 (`bridge.py:447`, `:509`, `:534`). The 3.14.2 figure appears only in `README.md` and `AGENTS.md`; `hacs.json` declares the Home Assistant floor (`2026.11.0`) and no Python version, so the contract no longer attributes a floor to `hacs.json`.
- **UNVERIFIABLE** - "Ten modules are kept byte-identical to `home-assistant/core`": no upstream commit is recorded anywhere in the tree, so identity cannot be confirmed. The contract states it as a convention with that caveat.

## custom_components/EGM.md

- **FIXED** - "which is the same layout, so the relative links below stay valid in both the repository and an installed tree": a dev install copies only `custom_components/samsungtv_custom/`, so this file and the root blueprint do not exist in an installed tree. The contract now says the package contract travels with the copy and the two repository-level files do not.

## custom_components/samsungtv_custom/EGM.md

- **FIXED** - "The base implementations notify an empty list" for all three overridables: `async_select_source` raises `NotImplementedError` in the base (`bridge.py:358`-`362`) while the two list requesters notify an empty mapping (`bridge.py:334`-`356`).
- **FIXED** - the source-list merge was documented as a prefix rule. The tree now routes it through `_covers_static_source` (`media_player.py:107`-`125`, used at `:182`-`:196`): only the exact name or a numbered variant (`HDMI 1`, `HDMI1`) drops a static entry, so `TV Plus` no longer removes `TV`. This source changed during the audit and the contract follows the code on disk.
- **FIXED** - "`available` is `False` on `auth_failed`, and otherwise requires ...": the guard is `if not super().available or self._bridge.auth_failed` (`entity.py:63`), so `last_update_success` is an additional gate that the exhaustive-looking list omitted.
- **FIXED** - "unsubscribes and stops the server on removal or when the TV reports off": the off branch only unsubscribes DMR services and returns (`media_player.py:233`-`236`); `AiohttpNotifyServer.async_stop_server()` is reached solely from `_async_shutdown_dmr` (`media_player.py:359`-`368`), so the notify server keeps listening while the TV is off.

## custom_components/samsungtv_custom/triggers/EGM.md

- **FIXED** - "renaming the file changes the platform id": it also breaks dispatch, because `trigger.py:16`-`18` keys `TRIGGERS` on the literal `"turn_on"` and `_get_trigger_platform` raises `ValueError` for any other submodule.
- **FIXED** - "safe to call once from `async_on_remove`": nothing in this package hands the returned callback to `async_on_remove`; it goes back to Home Assistant's automation teardown. The only `async_on_remove` in the chain is the entity registering its `PluggableAction` (`entity.py:78`-`82`).
- **FIXED** - "`__init__.py` is intentionally empty": it contains a module docstring.

## scripts/EGM.md

- **FIXED** - "Every path is resolved from `__file__` ... never from the working directory": at audit time `verify_repo.py` ran `git ls-files`, and read the returned paths, with no `cwd`. Measured then: 41 tracked files from the repository root, 8 from `scripts/`. The contract now describes the corrected script.
- **FIXED (follow-up)** - the same finding was a defect in the checker, not only in the contract: run from `scripts/`, it audited that subdirectory and still printed "all checks passed", the silent partial green its sibling `verify_imports.py` guards against. Fixed in `scripts/verify_repo.py` in this turn; evidence below.
- **FIXED** - "a missing source file, class or definition ... as a `StopIteration` traceback": a missing source file is a printed `FAIL` and exit 1 in both extractors (`verify_keychain.py:16`-`18`, `verify_protocol.py:35`-`37`); a missing constant raises `KeyError` from `load_constant` (`verify_protocol.py:87`) while `verify_sources.py:102`-`103` prints `FAIL` for the same case.
- **FIXED** - "both envelope nestings" for `verify_apps.py`: `parse_installed_apps` accepts only `data.data` (`bridge.py:209`-`214`) and the script builds only that shape (`verify_apps.py:87`-`89`). Both-envelope coverage belongs to `parse_sources` and `verify_sources.py:126`-`147`.
- **FIXED** - "a wrong bound would still satisfy the two clamp checks": ten assertions read `KEYPRESS_*` out of the module (`verify_keychain.py:114`, `:121`, `:124`, `:137`, `:148`, `:149`, `:154`, `:157`, `:162`, `:167`), including the default-delay expectation, so a wrong bound leaves most of them green.
- **FIXED** - "execute their checks at module level (the module calls `sys.exit(1)` at the end)" did not describe `verify_keychain.py`, whose checks live in `async def main()` and whose module ends with `asyncio.run(main())` (`verify_keychain.py:102`, `:179`).

## Resolution: scripts/verify_repo.py

The defect above was fixed rather than only documented. The script now resolves `ROOT` from its own location once,
passes `cwd=ROOT` to every git call, reads tracked paths as `ROOT / name`, and refuses to run at all when
`git rev-parse --show-toplevel` disagrees with `ROOT`. That guard is not what fixes the count: `cwd=ROOT` does, and the guard covers a misplaced copy of the script. Removing `cwd=ROOT` today drops the count back to 8, and the reads then fail with exit 1 rather than passing.

| Check | Before | After |
| --- | --- | --- |
| Run from the repository root | 41 tracked files, exit 0 | 41 tracked files, exit 0 |
| Run from `scripts/` | 8 tracked files, exit 0 (silent partial green) | 41 tracked files, exit 0 |
| Copy placed one level below the root | no guard existed | `FAIL ... would audit the wrong tree`, exit 1 |
| Scratch repo with a tracked `.pyc` and a file with no trailing newline | not measured | 3 problems printed, exit 1 |

The last row is the negative control: it proves the newline and byte-compiled checks still fire, so the green run on this
repository is not a check that never fails. The scratch repository was created under `%TEMP%\verify_repo_control`; the
local policy refuses deletion outside the workspace, so it was left in place rather than removed by another route.

## Notes on a moving tree

- `scripts/verify_keychain.py` was rewritten by a parallel session during the audit, replacing wall-clock timing with a `SleepRecorder`; the contract describes the recorder, not the previous timing behaviour.
- `custom_components/samsungtv_custom/media_player.py` gained `_covers_static_source` and the narrowed merge rule during the audit; the contract was re-read against the new source afterwards.
- `scripts/verify_repo.py` is the only tracked file this task modified, and the change is the resolution described above. The other tracked modifications in `git status` belong to the parallel session.
- No contract lists a claim that was true only of `git HEAD`.

## Verification after the corrections

- All eight scripts exit `0` from the repository root and from `scripts/` alike; `verify_repo.py` reports the same 41 tracked files from either.
- `python -m compileall -q custom_components/samsungtv_custom` exits `0`.
- `ruff check custom_components/samsungtv_custom scripts` reports all checks passed, over the modified checker included.
- All five contracts are CRLF with a trailing newline, and every relative link resolves.
