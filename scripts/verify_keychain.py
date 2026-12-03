"""Verification of the chained-key parser in media_player.py, extracted from source."""
import ast
import asyncio
import contextlib
import pathlib
import sys

# Resolve from this file so the script works from any working directory.
SRC = (
    pathlib.Path(__file__).resolve().parent.parent
    / "custom_components"
    / "samsungtv_custom"
    / "media_player.py"
)

if not SRC.is_file():
    print(f"FAIL   {SRC} not found")
    sys.exit(1)

tree = ast.parse(SRC.read_text(encoding="utf-8"))

cls = next(
    n
    for n in tree.body
    if isinstance(n, ast.ClassDef) and n.name == "SamsungTVDevice"
)
target = next(
    n
    for n in cls.body
    if isinstance(n, ast.AsyncFunctionDef) and n.name == "_async_send_key_chain"
)
# The parser delegates the clamp to a module-level helper, so it has to be
# extracted alongside it or the call resolves to nothing.
delay_fn = next(
    n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "keychain_delay"
)

# constants the parser closes over, read from the real module
consts = {}
for node in tree.body:
    if isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id.isupper():
                with contextlib.suppress(ValueError, TypeError):
                    consts[t.id] = ast.literal_eval(node.value)


class SleepRecorder:
    """Stand-in for the asyncio module that records the delays requested.

    The contract under test is *which* delay the parser asks for, not how long
    the event loop actually sleeps. Timing it with a monotonic clock made this
    script fail whenever the loop added a few milliseconds to a 0.5 s sleep
    (0.51 != 0.5), and it spent real seconds sleeping on every run.
    """

    def __init__(self):
        self.delays = []

    async def sleep(self, delay):
        self.delays.append(delay)


recorder = SleepRecorder()
ns = {"asyncio": recorder, **{k: v for k, v in consts.items() if "KEYPRESS" in k}}
exec(compile(ast.Module(body=[delay_fn, target], type_ignores=[]), str(SRC), "exec"), ns)

send_chain = ns["_async_send_key_chain"]
keychain_delay = ns["keychain_delay"]


class Entity:
    """Minimal stand-in recording what the entity would send."""

    def __init__(self):
        self.sent = []

    async def _async_send_keys(self, keys):
        self.sent.append(keys[0])


entity = Entity()
send_chain.__get__(entity)

failures = []


async def run(chain):
    entity.sent.clear()
    recorder.delays.clear()
    await send_chain(entity, chain)
    return entity.sent[:], list(recorder.delays)


def check(label, got, expected):
    ok = got == expected
    if not ok:
        failures.append(label)
    print(f"{'PASS' if ok else 'FAIL':<6} {label:<48} got={got!r}")


async def main():
    for const in ("KEYPRESS_MIN_DELAY", "KEYPRESS_MAX_DELAY", "KEYPRESS_DEFAULT_DELAY"):
        print(f"    {const} = {ns.get(const)!r}")
    print()

    sent, delays = await run("KEY_HOME")
    check("single key", (sent, delays), (["KEY_HOME"], []))

    sent, delays = await run("KEY_HOME+KEY_EXIT")
    check(
        "two keys get KEYPRESS_DEFAULT_DELAY",
        (len(sent), delays),
        (2, [ns["KEYPRESS_DEFAULT_DELAY"]]),
    )

    sent, delays = await run("KEY_SOURCES+500+KEY_ENTER")
    check("explicit delay honoured", (sent, delays), (["KEY_SOURCES", "KEY_ENTER"], [0.5]))

    sent, delays = await run("KEY_SOURCES+10+KEY_ENTER")
    check("tiny delay clamped to min", delays, [ns["KEYPRESS_MIN_DELAY"]])

    sent, delays = await run("KEY_SOURCES+99999+KEY_ENTER")
    check("huge delay clamped to max", delays, [ns["KEYPRESS_MAX_DELAY"]])

    sent, delays = await run("KEY_TV+")
    check("trailing plus sends nothing extra", sent, ["KEY_TV"])

    sent, delays = await run(" KEY_TV + 100 + KEY_ENTER ")
    check("whitespace tolerated", sent, ["KEY_TV", "KEY_ENTER"])

    # "-100".isdigit() is False, so a signed delay used to fall through to the
    # key branch and be sent to the TV as a key code it silently ignores. The
    # chain then ran with no delay where the author asked for one.
    sent, delays = await run("KEY_A+-100+KEY_B")
    check("signed delay is not sent as a key", sent, ["KEY_A", "KEY_B"])
    check("signed negative clamps to min", delays, [ns["KEYPRESS_MIN_DELAY"]])

    sent, delays = await run("KEY_A++100+KEY_B")
    check("leading plus delay is not sent as a key", sent, ["KEY_A", "KEY_B"])

    sent, delays = await run("KEY_EXIT+KEY_EXIT+KEY_ENTER")
    check("three keys", sent, ["KEY_EXIT", "KEY_EXIT", "KEY_ENTER"])

    # "²".isdigit() is True but int("²") raises ValueError, so a chain
    # containing one used to abort out of async_play_media and leave the
    # remaining segments unsent.
    check("superscript is not a valid delay", keychain_delay("²"), ns["KEYPRESS_MAX_DELAY"])
    check("circled digit is not a valid delay", keychain_delay("①"), ns["KEYPRESS_MAX_DELAY"])
    # CPython refuses int() above its 4300-digit conversion limit.
    check(
        "digit run over the int() limit clamps to max",
        keychain_delay("9" * 5000),
        ns["KEYPRESS_MAX_DELAY"],
    )
    check("normal delay still parsed", keychain_delay("500"), 0.5)
    check("tiny delay still clamps to min", keychain_delay("10"), ns["KEYPRESS_MIN_DELAY"])

    # End to end: the chain completes and both keys are still delivered.
    sent, delays = await run("KEY_A+²+KEY_B")
    check("hostile segment does not abort the chain", sent, ["KEY_A", "KEY_B"])
    check("hostile segment waits the max delay", delays, [ns["KEYPRESS_MAX_DELAY"]])

    oversized = "KEY_A+" + "9" * 5000 + "+KEY_B"
    sent, delays = await run(oversized)
    check("oversized segment does not abort the chain", sent, ["KEY_A", "KEY_B"])
    check("oversized segment waits the max delay", delays, [ns["KEYPRESS_MAX_DELAY"]])

    sent, delays = await run(oversized)
    check("oversized segment stays a delay, not a key", sent, ["KEY_A", "KEY_B"])

    print()
    if failures:
        print(f"{len(failures)} CHECK(S) FAILED: {failures}")
        sys.exit(1)
    print("all checks passed")


asyncio.run(main())
