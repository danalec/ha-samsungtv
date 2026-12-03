# scripts

## Overview

Eight standalone verification scripts that substitute for the test suite this repository does not have. Five of them -
`verify_apps.py`, `verify_keychain.py`, `verify_protocol.py`, `verify_power.py` and `verify_sources.py` - read the
*shipped* module with `ast`, compile the real function definitions out of it, and drive them against stubs.
`verify_imports.py` walks the relative import graph with `ast` without compiling anything, and `verify_strings.py` and
`verify_repo.py` check the translation payload and repository hygiene by reading JSON and `git ls-files`. No script
imports Home Assistant, so the whole directory runs on a bare CPython 3.14 with no install step.

For the five that extract, the design constraint is the reason for the `ast` step: a copy of the function in the test
would keep passing after the shipped function broke. Extracting means a renamed or deleted definition is itself a
failure - reported as a `FAIL` line and exit `1` by `verify_apps.py`, `verify_power.py` and `verify_sources.py`, which
guard for the definition explicitly, and as a `StopIteration` traceback by `verify_keychain.py` and `verify_protocol.py`,
which use a bare `next()`.

`verify.yaml` runs all eight plus `ruff` and `compileall` on every push to `master` and every pull request, and its lint
step covers this directory as well as the component.

| Script | Source it reads | What it pins |
| --- | --- | --- |
| `verify_apps.py` | `bridge.parse_installed_apps` | app list parsing: the single `data.data` envelope, name ordering, and 21 shapes that produce `{}` instead of raising out of the receive loop |
| `verify_keychain.py` | `media_player._async_send_key_chain`, `media_player.keychain_delay` | chain grammar: which delays are requested, clamping, signed and leading-`+` segments, superscripts, circled digits, 5000-digit runs, whitespace, trailing separator |
| `verify_imports.py` | every `*.py` under the component | every relative import resolves to a module or a package; a run that checks zero imports fails |
| `verify_strings.py` | `strings.json`, `translations/*.json` | leaf-for-leaf parity, non-empty string values, and no unresolvable `[%key:...%]` placeholder |
| `verify_protocol.py` | `bridge.model_requires_encryption`, `model_may_require_encryption`, `SamsungTVWSBridge._remote_event`, `SamsungTVWSBridge.async_is_on` | the model-to-transport matrix, refused-token detection, the malformed `ms.error` payloads that must not raise, and `PowerState` reads from an unvalidated REST payload |
| `verify_power.py` | `entity.is_valid_mac`, `entity.MAC_RE`, `entity.SamsungTVEntity.async_turn_on`, `media_player.SamsungTVDevice.supported_features` | MAC acceptance and rejection, the wake-on-LAN/turn-on decision matrix, and whether `TURN_ON` is advertised |
| `verify_sources.py` | `bridge.parse_sources`, `media_player._update_sources`, `media_player.async_select_source` | source-list merging, duplicate suppression, and the switch-by-id / app-launch / key-fallback routing order |
| `verify_repo.py` | `git ls-files`, `git rev-parse --show-toplevel`, and file bytes | no tracked `.pyc`/`.pyo`, every tracked UTF-8 file ends with a newline, and the audit runs on the worktree root |

## Interface

Every script is a program, not a library, and every one exits `1` on any failed check and `0` when all checks pass.

- `verify_apps.py`, `verify_protocol.py`, `verify_power.py` and `verify_sources.py` run their checks at module level.
  `verify_keychain.py` puts them in `async def main()` and ends the module with `asyncio.run(main())`.
  `verify_imports.py` runs at import as well. In every one of these the failed-check path calls `sys.exit(1)` before the
  module could be reused as a library.
- `verify_repo.py` and `verify_strings.py` expose `main() -> int` and call it under `if __name__ == "__main__"`, which
  makes them the only two that can be imported without side effects.
- Script-local helpers repeat under the same names in several files: `check(label, got, expected)` (plus
  `check_no_raise` in `verify_apps.py`), `load_function(...)`, `load_constant(...)`, and per-script fakes - an entity, a
  bridge, a `FakeHass`, or none at all where plain dicts are enough. The duplication is deliberate: the directory has no
  shared module, so every script runs alone without importing a sibling.

## Invariants

- Every path is resolved from `__file__` (`Path(__file__).resolve().parent.parent / ...`), never from the process
  working directory, so all eight give the same answer from anywhere. `verify_repo.py` handles it explicitly: `ROOT`
  comes from `__file__`, every git call passes `cwd=ROOT` so the tracked list is the whole repository rather than the
  caller's directory, each tracked name is read as `ROOT / name`, and the script refuses to run unless `ROOT` is the
  worktree top level reported by `git rev-parse --show-toplevel`. An earlier revision passed no `cwd` and read bare
  `Path(name)`, so run from `scripts/` it audited 8 tracked files instead of 41 and still printed `all checks passed`.
  The guard is not what fixes the count - `cwd=ROOT` does, and the guard only catches a copy of the script misplaced
  below the top level. Removing `cwd=ROOT` today drops the count back to 8, and the reads then fail with exit 1 instead
  of passing.
- A missing source file is a printed `FAIL` and exit `1` in every extractor (`verify_keychain.py` and
  `verify_protocol.py` included). A missing class or definition is a `StopIteration` from the bare `next()` in
  `verify_keychain.py` and `verify_protocol.py`, and a printed `FAIL` in `verify_apps.py`, `verify_power.py` and
  `verify_sources.py`. A missing constant is a `KeyError` from `load_constant` in `verify_protocol.py` and a printed
  `FAIL` in `verify_sources.py`. No path is silent, and none of them produces a passing run.
- Functions are extracted by name with `ast` and compiled from the shipped source. `verify_power.py` drops every
  decorator because a `@property` object cannot be bound with `MethodType`, and says so inline; `verify_protocol.py`
  seeds `override` as a pass-through instead. No script edits the shipped file.
- `verify_keychain.py` injects its own `SleepRecorder` object as the `asyncio` name in the extraction namespace, so the
  extracted chain calls a recorder instead of the event loop and each assertion is the list of delays requested, never
  elapsed time. The checks stay exact and instant, and the script deliberately cannot observe how long a real
  `asyncio.sleep` takes - that is a different contract, and a live one, not this script's.
- A check that verifies nothing is a failure: `verify_imports.py` exits `1` when zero relative imports were found,
  `verify_strings.py` exits `1` when `strings.json` has no leaf keys or `translations/` is empty, and `verify_repo.py`
  refuses to run against a tree that is not the worktree root.
- `verify_repo.py` inspects only tracked files, so untracked scratch files cannot fail the run. Binary files are detected
  by failing to decode as UTF-8 and are skipped, and empty files are skipped rather than reported.
- `verify_repo.py` needs `git` on `PATH` and a repository; it reports a missing executable, a failing git command and an
  empty `git ls-files` separately.
- Expected values are independent literals except in `verify_keychain.py`, which reads the `KEYPRESS_*` constants out of
  `media_player.py` and compares against them in ten assertions (`:114`, `:121`, `:124`, `:137`, `:148`, `:149`, `:154`,
  `:157`, `:162`, `:167`). Raising or lowering a bound therefore keeps most of those checks green by construction; the
  literal expectations that would catch a changed component are the explicit `0.5` delay, the model-to-transport matrix
  in `verify_protocol.py`, the routing decisions in `verify_sources.py` and the MAC list in `verify_power.py`.
- Do not weaken an assertion to make a run green. The checks exist because each one was seen red against a copy of the
  code with the feature removed.

## Side Effects

- Read-only disk access to the component sources, `strings.json`, `translations/`, and `scripts/` itself.
- `verify_repo.py` spawns `git ls-files -z` and `git rev-parse --show-toplevel` as subprocesses, both with `cwd` set to
  the worktree root. No script writes a file, opens a socket, or mutates the repository.

## Verification

- The directory verifies the component, so running it is the verification:
  `python scripts/verify_apps.py`, `python scripts/verify_keychain.py`, `python scripts/verify_imports.py`,
  `python scripts/verify_strings.py`, `python scripts/verify_protocol.py`, `python scripts/verify_power.py`,
  `python scripts/verify_sources.py`, `python scripts/verify_repo.py`
- Full local gate before a pull request: the eight scripts, `ruff check custom_components/samsungtv_custom scripts`, and
  `python -m compileall -q custom_components/samsungtv_custom`.
