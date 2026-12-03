#!/usr/bin/env python3
"""Verify direct input source switching.

Two halves, because the feature spans two files:

- bridge.parse_sources turns the TV's ed.sourcesChanged reply into
  {name: id}. Firmware nests that payload in two different ways, and a
  wrong guess would be worse than not having the feature, so the parser is
  expected to return an empty mapping for anything it does not recognise.
- media_player decides what the source list contains and which route a
  selection takes: exact switch by id, app launch, or key fallback.

Both are read out of the shipped files with ast. Run it directly:

    python scripts/verify_sources.py
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
COMPONENT = ROOT / "custom_components" / "samsungtv_custom"
BRIDGE = COMPONENT / "bridge.py"
MEDIA_PLAYER = COMPONENT / "media_player.py"

for required in (BRIDGE, MEDIA_PLAYER):
    if not required.is_file():
        print(f"FAIL   {required} not found")
        sys.exit(1)

BRIDGE_TREE = ast.parse(BRIDGE.read_text(encoding="utf-8"))
MEDIA_TREE = ast.parse(MEDIA_PLAYER.read_text(encoding="utf-8"))

failures: list[str] = []


def check(label: str, got: object, expected: object) -> None:
    """Compare one value and record the result."""
    ok = got == expected
    if not ok:
        failures.append(f"{label}: got {got!r}, expected {expected!r}")
    print(f"{'PASS' if ok else 'FAIL':<6} {label:<58} got={got!r}")


def load_function(
    tree: ast.Module,
    path: pathlib.Path,
    name: str,
    class_name: str | None = None,
    extra_globals: dict[str, object] | None = None,
) -> object:
    """Pull one definition out of a module and compile it.

    A missing definition is a hard failure with a message, not a traceback:
    it means the feature this script guards is not in the component at all.
    """
    body = tree.body
    if class_name is not None:
        body = next(
            (
                n.body
                for n in tree.body
                if isinstance(n, ast.ClassDef) and n.name == class_name
            ),
            None,
        )
    if body is None:
        print(f"FAIL   class {class_name} not found in {path.name}")
        sys.exit(1)
    func = next(
        (
            n
            for n in body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
        ),
        None,
    )
    if func is None:
        where = f"{class_name}." if class_name else ""
        print(f"FAIL   {path.name} defines no {where}{name} - the feature is missing")
        sys.exit(1)
    namespace: dict[str, object] = dict(extra_globals or {})
    exec(  # noqa: S102
        compile(ast.Module(body=[func], type_ignores=[]), str(path), "exec"),
        namespace,
    )
    return namespace[name]


def load_constant(tree: ast.Module, name: str) -> object:
    """Read one module-level constant."""
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(node.value)
    print(f"FAIL   constant {name} not found - the feature is missing")
    sys.exit(1)


parse_sources = load_function(
    BRIDGE_TREE,
    BRIDGE,
    "parse_sources",
    extra_globals={"ED_SOURCES_EVENT": load_constant(BRIDGE_TREE, "ED_SOURCES_EVENT")},
)

TV_SOURCES = [
    {"id": "hdmi:1,0", "name": "HDMI 1", "ispc": False},
    {"id": "hdmi:2,0", "name": "HDMI 2", "ispc": False},
    {"id": "tv", "name": "Terrestrial", "ispc": False},
]
EXPECTED = {"HDMI 1": "hdmi:1,0", "HDMI 2": "hdmi:2,0", "Terrestrial": "tv"}

# --------------------------------------------------------------------------
# 1. Parsing the reply
# --------------------------------------------------------------------------
print("parse_sources")
print()

check(
    "event in the envelope",
    parse_sources(
        "ed.sourcesChanged",
        {"event": "ed.sourcesChanged", "data": {"sources": TV_SOURCES}},
    ),
    EXPECTED,
)
check(
    "event nested inside data",
    parse_sources(
        "ms.channel.emit",
        {
            "event": "ms.channel.emit",
            "data": {
                "event": "ed.sourcesChanged",
                "data": {"sources": TV_SOURCES},
            },
        },
    ),
    EXPECTED,
)
check(
    "unrelated event",
    parse_sources("ed.apps.launch", {"event": "ed.apps.launch", "data": {}}),
    {},
)
check(
    "missing data",
    parse_sources("ed.sourcesChanged", {"event": "ed.sourcesChanged"}),
    {},
)
check(
    "sources not a list",
    parse_sources(
        "ed.sourcesChanged",
        {"event": "ed.sourcesChanged", "data": {"sources": "nope"}},
    ),
    {},
)
check(
    "entries without name or id are skipped",
    parse_sources(
        "ed.sourcesChanged",
        {
            "event": "ed.sourcesChanged",
            "data": {
                "sources": [
                    {"id": "hdmi:1,0", "name": "HDMI 1"},
                    {"id": "hdmi:2,0"},
                    {"name": "no id"},
                    {"id": 7, "name": "wrong type"},
                    "not a dict",
                ]
            },
        },
    ),
    {"HDMI 1": "hdmi:1,0"},
)
check(
    "non-dict response",
    parse_sources("ed.sourcesChanged", ["not", "a", "dict"]),
    {},
)
check(
    "empty sources list",
    parse_sources(
        "ed.sourcesChanged", {"event": "ed.sourcesChanged", "data": {"sources": []}}
    ),
    {},
)

# --------------------------------------------------------------------------
# 2. The source list the entity exposes
# --------------------------------------------------------------------------
print()
print("source list")
print()

SOURCES = {"TV": "KEY_TV", "HDMI": "KEY_HDMI"}

# _update_sources delegates the "is this static entry already covered?" decision
# to a module-level helper, so it has to be extracted alongside it or the call
# resolves to nothing.
covers_static_source = load_function(MEDIA_TREE, MEDIA_PLAYER, "_covers_static_source")
resolve_source_name = load_function(MEDIA_TREE, MEDIA_PLAYER, "_resolve_source_name")
parse_app_launch = load_function(BRIDGE_TREE, BRIDGE, "parse_app_launch")

update_sources = load_function(
    MEDIA_TREE,
    MEDIA_PLAYER,
    "_update_sources",
    class_name="SamsungTVDevice",
    extra_globals={"SOURCES": SOURCES, "_covers_static_source": covers_static_source},
)


class FakeSourceEntity:
    """Stand-in exposing only what _update_sources touches."""

    _sources: dict[str, str] | None
    _app_list: dict[str, str] | None

    def __init__(self, sources: dict[str, str] | None, apps: dict[str, str] | None) -> None:
        self._sources = sources
        self._app_list = apps
        self._attr_source_list: list[str] = []
        self.update_sources = types.MethodType(update_sources, self)
        self.update_sources()


check(
    "no reports: static sources only",
    FakeSourceEntity(None, None)._attr_source_list,
    ["TV", "HDMI"],
)
check(
    "reported inputs replace the generic HDMI",
    FakeSourceEntity({"HDMI 1": "hdmi:1,0", "HDMI 2": "hdmi:2,0"}, None)._attr_source_list,
    ["TV", "HDMI 1", "HDMI 2"],
)
check(
    "reported inputs supersede the static ones entirely",
    FakeSourceEntity({"TV": "tv", "HDMI 1": "hdmi:1,0"}, None)._attr_source_list,
    ["TV", "HDMI 1"],
)
check(
    "an unrelated reported name keeps the static entries",
    FakeSourceEntity({"Terrestrial": "tv"}, None)._attr_source_list,
    ["TV", "HDMI", "Terrestrial"],
)
# A reported name that only shares a prefix with a static entry is a different
# input. Dropping the static "TV" there would leave select_source("TV") with
# nothing to fall back to.
check(
    "a prefix-only reported name keeps the static entry",
    FakeSourceEntity({"TV Plus": "tvplus:0,0"}, None)._attr_source_list,
    ["TV", "HDMI", "TV Plus"],
)
check(
    "a numbered variant still replaces the generic entry",
    FakeSourceEntity({"HDMI1": "hdmi:1,0"}, None)._attr_source_list,
    ["TV", "HDMI1"],
)
check(
    "apps are appended last",
    FakeSourceEntity(
        {"HDMI 1": "hdmi:1,0"}, {"Netflix": "11101200001"}
    )._attr_source_list,
    ["TV", "HDMI 1", "Netflix"],
)
check(
    "apps only",
    FakeSourceEntity(None, {"Netflix": "11101200001"})._attr_source_list,
    ["TV", "HDMI", "Netflix"],
)
# An app can share its name with a reported input. select_source checks inputs
# first, so appending the duplicate would show the same label twice and make
# the app unreachable.
check(
    "an app colliding with an input is not listed twice",
    FakeSourceEntity({"Netflix": "hdmi:3,0"}, {"Netflix": "11101200001"})._attr_source_list,
    ["TV", "HDMI", "Netflix"],
)
check(
    "a colliding app keeps the other apps",
    FakeSourceEntity(
        {"Netflix": "hdmi:3,0"}, {"Netflix": "11101200001", "Spotify": "3201606009684"}
    )._attr_source_list,
    ["TV", "HDMI", "Netflix", "Spotify"],
)

# --------------------------------------------------------------------------
# 3. The coverage rule itself
# --------------------------------------------------------------------------
print()
print("generic-entry coverage rule")
print()

check("exact name covers the static entry", covers_static_source("TV", "TV"), True)
check("spaced number covers it", covers_static_source("HDMI", "HDMI 1"), True)
check("unspaced number covers it", covers_static_source("HDMI", "HDMI1"), True)
check("prefix only does not cover it", covers_static_source("TV", "TV Plus"), False)
check("unrelated name does not cover it", covers_static_source("HDMI", "Terrestrial"), False)
check("shorter name does not cover it", covers_static_source("HDMI", "HD"), False)

# --------------------------------------------------------------------------
# 4. Which route a selection takes
# --------------------------------------------------------------------------
print()
print("async_select_source routing")
print()


class HomeAssistantError(Exception):
    """Stand-in for the real one; only its presence matters here."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(kwargs.get("translation_key", "error"))
        self.kwargs = kwargs


select_source = load_function(
    MEDIA_TREE,
    MEDIA_PLAYER,
    "async_select_source",
    class_name="SamsungTVDevice",
    extra_globals={
        "SOURCES": SOURCES,
        "HomeAssistantError": HomeAssistantError,
        "DOMAIN": "samsungtv_custom",
        "override": lambda func: func,
        "_resolve_source_name": resolve_source_name,
    },
)


class FakeBridge:
    """Records what the entity asked the bridge to do."""

    def __init__(self) -> None:
        self.selected: list[str] = []

    async def async_select_source(self, source_id: str) -> None:
        self.selected.append(source_id)


class FakeSelectEntity:
    """Stand-in for the parts of SamsungTVDevice select_source touches."""

    def __init__(self, sources: dict[str, str] | None, apps: dict[str, str] | None) -> None:
        self._sources = sources
        self._app_list = apps
        self._bridge = FakeBridge()
        self.launched: list[str] = []
        self.keys: list[str] = []
        self.entity_id = "media_player.samsung_tv"
        self._attr_source_list = [*SOURCES, *(sources or {}), *(apps or {})]
        self.select_source = types.MethodType(select_source, self)

    async def _async_launch_app(self, app_id: str) -> None:
        self.launched.append(app_id)

    async def _async_send_keys(self, keys: list[str]) -> None:
        self.keys.extend(keys)


def select_for(
    source: str, sources: dict[str, str] | None, apps: dict[str, str] | None
) -> tuple[FakeSelectEntity, str | None]:
    """Run select_source and report which error came out, if any."""
    entity = FakeSelectEntity(sources, apps)
    try:
        asyncio.run(entity.select_source(source))
    except HomeAssistantError as err:
        return entity, err.kwargs.get("translation_key")
    return entity, None


entity, error = select_for("HDMI 2", {"HDMI 1": "hdmi:1,0", "HDMI 2": "hdmi:2,0"}, None)
check("known input -> exact switch by id", entity._bridge.selected, ["hdmi:2,0"])
check("known input -> no key fallback", entity.keys, [])
check("known input -> no error", error, None)

entity, error = select_for("HDMI", None, None)
check("static source without a report -> key fallback", entity.keys, ["KEY_HDMI"])
check("static source without a report -> no switch", entity._bridge.selected, [])
check("static source without a report -> no error", error, None)

entity, error = select_for("Netflix", {"HDMI 1": "hdmi:1,0"}, {"Netflix": "11101200001"})
check("app name -> app launch", entity.launched, ["11101200001"])
check("app name -> no switch", entity._bridge.selected, [])

entity, error = select_for("Nope", {"HDMI 1": "hdmi:1,0"}, None)
check("unknown source -> source_unsupported", error, "source_unsupported")

# A TV that reported a source literally named "HDMI" must not be shadowed by
# the static entry, but must still resolve.
entity, error = select_for("HDMI", {"HDMI": "hdmi:0,0"}, None)
check("reported name shadows the static key", entity._bridge.selected, ["hdmi:0,0"])

# The static entry survives a prefix-only report, so the key fallback still
# resolves it instead of raising source_unsupported.
entity, error = select_for("TV", {"TV Plus": "tvplus:0,0"}, None)
check("prefix-only report -> static TV still selectable", entity.keys, ["KEY_TV"])
check("prefix-only report -> no switch by id", entity._bridge.selected, [])
check("prefix-only report -> no error", error, None)

# A name that differs only in case or in padding still resolves, so an
# automation does not have to match the TV's exact label.
entity, error = select_for("hdmi 2", {"HDMI 1": "hdmi:1,0", "HDMI 2": "hdmi:2,0"}, None)
check("case-insensitive name -> exact switch by id", entity._bridge.selected, ["hdmi:2,0"])
check("case-insensitive name -> no error", error, None)

entity, error = select_for("  HDMI 1  ", {"HDMI 1": "hdmi:1,0"}, None)
check("padded name -> exact switch by id", entity._bridge.selected, ["hdmi:1,0"])

entity, error = select_for("tv", None, None)
check("case-insensitive static name -> key fallback", entity.keys, ["KEY_TV"])

entity, error = select_for("netflix", None, {"Netflix": "11101200001"})
check("case-insensitive app name -> app launch", entity.launched, ["11101200001"])

# The error now says what the entity does accept.
unknown = FakeSelectEntity({"HDMI 1": "hdmi:1,0"}, {"Netflix": "11101200001"})
try:
    asyncio.run(unknown.select_source("Nope"))
except HomeAssistantError as err:
    placeholders = err.kwargs.get("translation_placeholders", {})
    check(
        "unknown source -> the error lists the available sources",
        placeholders.get("available"),
        "TV, HDMI, HDMI 1, Netflix",
    )

# --------------------------------------------------------------------------
# 5. The resolver itself
# --------------------------------------------------------------------------
print()
print("source name resolution")
print()

check("exact name resolves to itself", resolve_source_name("HDMI 1", ["HDMI 1", "TV"]), "HDMI 1")
check("case-insensitive resolves", resolve_source_name("hdmi 1", ["HDMI 1", "TV"]), "HDMI 1")
check("padding is ignored", resolve_source_name("  TV  ", ["HDMI 1", "TV"]), "TV")
check("exact name wins over a looser match", resolve_source_name("TV", ["tv", "TV"]), "TV")
check("unknown name resolves to None", resolve_source_name("Nope", ["TV"]), None)
check("blank name resolves to None", resolve_source_name("   ", ["TV"]), None)
check("non-string resolves to None", resolve_source_name(None, ["TV"]), None)

# --------------------------------------------------------------------------
# 6. The ed.apps.launch payload
# --------------------------------------------------------------------------
print()
print("parse_app_launch")
print()

check(
    "appId is returned",
    parse_app_launch({"event": "ed.apps.launch", "data": {"appId": "11101200001"}}),
    "11101200001",
)
check("missing data", parse_app_launch({"event": "ed.apps.launch"}), None)
check("data is not a dict", parse_app_launch({"event": "ed.apps.launch", "data": "nope"}), None)
check("appId is not a string", parse_app_launch({"data": {"appId": 7}}), None)
check("appId is empty", parse_app_launch({"data": {"appId": ""}}), None)
check("response is not a dict", parse_app_launch(["nope"]), None)

# --------------------------------------------------------------------------
# 7. What the entity publishes
# --------------------------------------------------------------------------
print()
print("extra_state_attributes")
print()

extra_attrs = load_function(
    MEDIA_TREE,
    MEDIA_PLAYER,
    "extra_state_attributes",
    class_name="SamsungTVDevice",
    extra_globals={"override": lambda func: func},
)


class FakeAttrsEntity:
    """Stand-in exposing only what the property reads."""

    def __init__(self, sources, apps, last_source=None, last_app=None) -> None:
        self._sources = sources
        self._app_list = apps
        self._last_source = last_source
        self._last_app = last_app
        self.attributes = extra_attrs.__get__(self)


check(
    "the reported ids and the last commands are published",
    FakeAttrsEntity({"HDMI 1": "hdmi:1,0"}, {"Netflix": "11101200001"}, "HDMI 1", None).attributes,
    {
        "input_ids": {"HDMI 1": "hdmi:1,0"},
        "app_ids": {"Netflix": "11101200001"},
        "last_source": "HDMI 1",
        "last_app": None,
    },
)
check(
    "no reports publish empty mappings",
    FakeAttrsEntity(None, None).attributes,
    {"input_ids": {}, "app_ids": {}, "last_source": None, "last_app": None},
)

# --------------------------------------------------------------------------
# 8. The refresh service and the event callback
# --------------------------------------------------------------------------
print()
print("async_refresh_lists")
print()


class NullLogger:
    """Swallow the debug calls the extracted code makes."""

    def debug(self, *args: object, **kwargs: object) -> None:
        """Do nothing."""


refresh_lists = load_function(
    MEDIA_TREE,
    MEDIA_PLAYER,
    "async_refresh_lists",
    class_name="SamsungTVDevice",
    extra_globals={"LOGGER": NullLogger()},
)


class FakeEvent:
    """Records how often it was cleared."""

    def __init__(self) -> None:
        self.cleared = 0

    def clear(self) -> None:
        self.cleared += 1


class FakeRefreshEntity:
    """Stand-in for what async_refresh_lists touches."""

    def __init__(self) -> None:
        self._app_list_event = FakeEvent()
        self._sources_event = FakeEvent()
        self._host = "192.0.2.10"
        self.extra_updates = 0
        self.refresh = types.MethodType(refresh_lists, self)

    async def _async_extra_update(self) -> None:
        self.extra_updates += 1


entity = FakeRefreshEntity()
asyncio.run(entity.refresh())
check("refresh clears the app list event", entity._app_list_event.cleared, 1)
check("refresh clears the source list event", entity._sources_event.cleared, 1)
check("refresh asks for the lists again", entity.extra_updates, 1)

print()
print("_event_callback")
print()

event_callback = load_function(
    MEDIA_TREE,
    MEDIA_PLAYER,
    "_event_callback",
    class_name="SamsungTVDevice",
    extra_globals={
        "ED_APPS_LAUNCH_EVENT": "ed.apps.launch",
        "parse_app_launch": parse_app_launch,
        "LOGGER": NullLogger(),
        "callback": lambda func: func,
    },
)


class FakeEventEntity:
    """Stand-in for what _event_callback touches."""

    def __init__(self, entity_id: str | None = "media_player.samsung_tv") -> None:
        self._last_app = None
        self._host = "192.0.2.10"
        self.entity_id = entity_id
        self.writes = 0
        self.on_event = types.MethodType(event_callback, self)

    def async_write_ha_state(self) -> None:
        self.writes += 1


entity = FakeEventEntity()
entity.on_event("ed.apps.launch", {"event": "ed.apps.launch", "data": {"appId": "11101200001"}})
check("ed.apps.launch with an appId records the app", entity._last_app, "11101200001")
check("ed.apps.launch writes the state", entity.writes, 1)

entity = FakeEventEntity()
entity.on_event("ed.apps.launch", {"event": "ed.apps.launch", "data": {}})
check("ed.apps.launch without an appId records nothing", entity._last_app, None)
check("ed.apps.launch without an appId writes nothing", entity.writes, 0)

entity = FakeEventEntity()
entity.on_event("ed.something.new", {"event": "ed.something.new"})
check("an unknown event only gets logged", entity._last_app, None)
check("an unknown event writes nothing", entity.writes, 0)

entity = FakeEventEntity(entity_id=None)
entity.on_event("ed.apps.launch", {"event": "ed.apps.launch", "data": {"appId": "1"}})
check("before the entity is added nothing is written", entity.writes, 0)
check("before the entity is added the app is still recorded", entity._last_app, "1")

# --------------------------------------------------------------------------
# 9. Which domain the service lands in
# --------------------------------------------------------------------------
print()
print("entity service registration")
print()

# EntityPlatform registers an entity service under platform_name, and for a
# config entry that is config_entry.domain - the integration domain, never the
# platform domain. Read in core at 2026.11.0: entity_component.py:167 and :408,
# entity_platform.py:1320. The registration is pinned here so the name cannot
# drift back to the platform domain, which is not where the service lives.
setup_entry = next(
    n
    for n in MEDIA_TREE.body
    if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_setup_entry"
)
registrations = [
    node
    for node in ast.walk(setup_entry)
    if isinstance(node, ast.Call)
    and isinstance(node.func, ast.Attribute)
    and node.func.attr == "async_register_entity_service"
]
check("the service is registered once, on the platform", len(registrations), 1)
target = (
    registrations[0].func.value.id
    if registrations and isinstance(registrations[0].func.value, ast.Name)
    else None
)
check("the registration targets the platform object", target, "platform")

refresh_doc = next(
    n
    for n in ast.walk(MEDIA_TREE)
    if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_refresh_lists"
)
docstring = ast.get_docstring(refresh_doc) or ""
check(
    "the docstring names the service in the integration domain",
    "samsungtv_custom.refresh_lists" in docstring,
    True,
)

# A doc that names the platform domain sends users to a service that does not
# exist, so no shipped file may claim it.
WRONG_DOMAIN = "media_player." + "refresh_lists"
scanned = [
    *COMPONENT.rglob("*"),
    *ROOT.glob("*.md"),
    *(ROOT / "docs").glob("*.md"),
    *(ROOT / "scripts").glob("*.py"),
]
offenders = sorted(
    str(path.relative_to(ROOT))
    for path in scanned
    if path.is_file()
    and path.suffix in {".py", ".md", ".json", ".yaml"}
    and WRONG_DOMAIN in path.read_text(encoding="utf-8", errors="ignore")
)
check("no shipped file claims the platform domain", offenders, [])

print()
if failures:
    print(f"{len(failures)} CHECK(S) FAILED:")
    for failure in failures:
        print(f"  - {failure}")
    sys.exit(1)
print("all checks passed")
