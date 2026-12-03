#!/usr/bin/env python3
"""Verify that the modules taken from home-assistant/core have not drifted.

Ten modules in this component are identical to upstream at the pinned tag, and
the whole "upstream fidelity" rule in AGENTS.md rests on that. Nothing checked
it: a local edit to `__init__.py`, or a merge that mangled one of the ten,
would sit there until the next person re-diffed against an unnamed revision.

Line endings are normalised before comparing, because git's `core.autocrlf`
rewrites the working tree on Windows while the committed blob - and upstream -
are LF. Everything else is compared exactly.

This gate needs network access, and it fails when the download fails: a
fidelity check that silently passes offline is decorative.

Run it directly:

    python scripts/verify_upstream.py
"""

from __future__ import annotations

import http.client
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
COMPONENT = ROOT / "custom_components" / "samsungtv_custom"

# The revision this component was taken from. Bump it together with the files,
# never on its own: a pin that does not match the tree turns this into a gate
# that fails for the wrong reason.
UPSTREAM_REPO = "home-assistant/core"
UPSTREAM_TAG = "2026.11.0"
UPSTREAM_DIR = "homeassistant/components/samsungtv"

# Identical to upstream at UPSTREAM_TAG. Nothing listed here may be edited
# locally: a local change belongs in one of the DIVERGENT modules, marked in
# the source and listed in AGENTS.md.
IDENTICAL = (
    "__init__.py",
    "config_flow.py",
    "coordinator.py",
    "device_trigger.py",
    "diagnostics.py",
    "helpers.py",
    "remote.py",
    "trigger.py",
    "triggers/__init__.py",
    "triggers/turn_on.py",
)

# Diverges on purpose. Listed so the output shows what the pin does not cover.
DIVERGENT = ("bridge.py", "const.py", "entity.py", "media_player.py")

TIMEOUT = 30


def fetch(relative: str) -> bytes:
    """Download one upstream file at the pinned tag."""
    url = (
        f"https://raw.githubusercontent.com/{UPSTREAM_REPO}/{UPSTREAM_TAG}"
        f"/{UPSTREAM_DIR}/{relative}"
    )
    with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
        return response.read()


def normalise(data: bytes) -> bytes:
    """Collapse CRLF to LF so autocrlf cannot fake a difference."""
    return data.replace(b"\r\n", b"\n")


def describe_difference(local: bytes, upstream: bytes) -> str:
    """Say where two files start to differ."""
    local_lines = local.split(b"\n")
    upstream_lines = upstream.split(b"\n")
    for number, (left, right) in enumerate(zip(local_lines, upstream_lines), start=1):
        if left != right:
            return f"line {number}: local {left[:60]!r} != upstream {right[:60]!r}"
    return f"line count {len(local_lines)} != {len(upstream_lines)}"


def main() -> int:
    print(f"upstream pin: {UPSTREAM_REPO} @ {UPSTREAM_TAG}")
    print()

    failures: list[str] = []
    for relative in IDENTICAL:
        path = COMPONENT / relative
        if not path.is_file():
            print(f"FAIL   {relative:<24} missing locally")
            failures.append(f"{relative}: missing locally")
            continue

        try:
            upstream = normalise(fetch(relative))
        except (OSError, http.client.HTTPException) as err:
            print(f"FAIL   {relative:<24} cannot download from upstream: {err}")
            failures.append(f"{relative}: download failed ({err})")
            continue

        local = normalise(path.read_bytes())
        if local == upstream:
            print(f"PASS   {relative:<24} identical to upstream")
            continue

        detail = describe_difference(local, upstream)
        print(f"FAIL   {relative:<24} drifted: {detail}")
        failures.append(f"{relative}: {detail}")

    print()
    print("diverges on purpose, not compared here:")
    for relative in DIVERGENT:
        print(f"       {relative}")

    print()
    if failures:
        print(f"{len(failures)} MODULE(S) DRIFTED FROM UPSTREAM:")
        for failure in failures:
            print("  - " + failure)
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
