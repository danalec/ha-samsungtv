#!/usr/bin/env python3
"""Run the whole local gate with one command.

The gate is a dozen commands in the README, and a step nobody runs is a step
that rots. This runs every one of them, in the order CI runs them, and prints
one line per step:

    python scripts/verify_all.py             # everything
    python scripts/verify_all.py --offline   # skip the upstream fidelity check

The lint step pins the ruff version CI installs. A different ruff locally is
how a change goes green here and red there, so `uvx ruff@<version>` is
preferred and a bare `ruff` is only the fallback. When neither is on PATH the
step fails instead of skipping: a gate that quietly drops a check is worse than
no gate.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
COMPONENT = "custom_components/samsungtv_custom"

# The version .github/workflows/verify.yaml installs.
RUFF_VERSION = "0.16.10"

VERIFIERS = (
    "verify_apps.py",
    "verify_keychain.py",
    "verify_imports.py",
    "verify_strings.py",
    "verify_repo.py",
    "verify_protocol.py",
    "verify_power.py",
    "verify_sources.py",
    "verify_upstream.py",
)

# Lines of a failing step's output worth showing under its summary line.
TAIL = 12


def lint_command() -> list[str] | None:
    """Return the lint command, or None when no ruff can be run."""
    if shutil.which("uvx"):
        return ["uvx", f"ruff@{RUFF_VERSION}", "check", COMPONENT, "scripts"]
    if shutil.which("ruff"):
        return ["ruff", "check", COMPONENT, "scripts"]
    return None


def build_plan() -> list[tuple[str, list[str] | None]]:
    """Return the ordered gate steps as (label, command)."""
    plan: list[tuple[str, list[str] | None]] = [
        ("byte-compile", [sys.executable, "-m", "compileall", "-q", COMPONENT]),
        ("lint", lint_command()),
    ]
    plan.extend((verifier, [sys.executable, f"scripts/{verifier}"]) for verifier in VERIFIERS)
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the byte-compile, lint and verification steps."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="skip verify_upstream.py, which needs network access",
    )
    args = parser.parse_args()

    failures = 0
    for label, command in build_plan():
        if args.offline and label == "verify_upstream.py":
            print(f"SKIP   {label:<24} --offline: the upstream fidelity check needs network")
            continue

        if command is None:
            print(f"FAIL   {label:<24} no ruff and no uvx on PATH; the gate does not skip the lint")
            failures += 1
            continue

        started = time.monotonic()
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        elapsed = time.monotonic() - started
        status = "PASS" if result.returncode == 0 else "FAIL"
        print(f"{status}   {label:<24} exit={result.returncode} {elapsed:.1f}s")
        if result.returncode != 0:
            failures += 1
            output = (result.stdout + result.stderr).strip().splitlines()
            for line in output[-TAIL:]:
                print(f"       {line}")

    print()
    if failures:
        print(f"{failures} STEP(S) FAILED")
        return 1
    print("gate green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
