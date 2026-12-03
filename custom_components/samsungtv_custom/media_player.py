"""Support for interface with an Samsung TV."""

import asyncio
from collections.abc import Sequence
from typing import Any, override

from async_upnp_client.aiohttp import AiohttpNotifyServer, AiohttpSessionRequester
from async_upnp_client.client import UpnpDevice, UpnpService, UpnpStateVariable
from async_upnp_client.client_factory import UpnpFactory
from async_upnp_client.exceptions import (
    UpnpActionResponseError,
    UpnpCommunicationError,
    UpnpConnectionError,
    UpnpError,
    UpnpResponseError,
    UpnpXmlContentError,
)
from async_upnp_client.profiles.dlna import DmrDevice
from async_upnp_client.utils import async_get_local_ip
import probatio

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.async_ import create_eager_task

from .bridge import (
    ED_APPS_LAUNCH_EVENT,
    SamsungTVWSBridge,
    parse_app_launch,
)
from .const import CONF_SSDP_RENDERING_CONTROL_LOCATION, DOMAIN, LOGGER
from .coordinator import SamsungTVConfigEntry, SamsungTVDataUpdateCoordinator
from .entity import SamsungTVEntity, is_valid_mac

SOURCES = {"TV": "KEY_TV", "HDMI": "KEY_HDMI"}

SUPPORT_SAMSUNGTV = (
    MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.TURN_OFF
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_STEP
)


# Max delay waiting for app_list to return, as some TVs simply ignore the request
APP_LIST_DELAY = 3

# Same idea for the physical input list. A TV that never answers just keeps the
# static TV/HDMI sources and switches with key codes.
SOURCE_LIST_DELAY = 3

# Coordinator is used to centralize the data updates
PARALLEL_UPDATES = 0

# This integration's own media type for sending a raw key or a key chain.
# MediaType has no member for it, because it is specific to samsungtv.
MEDIA_TYPE_KEY = "send_key"

# Bounds applied to the explicit delay of a key chain, and the delay inserted
# between two consecutive keys. Samsung TVs drop keys that are pressed too fast.
KEYPRESS_MIN_DELAY = 0.2
KEYPRESS_MAX_DELAY = 2.0
KEYPRESS_DEFAULT_DELAY = 0.5

# Longest digit run any delay needs. Six digits already reaches
# KEYPRESS_MAX_DELAY, so a longer run cannot express anything more, and
# CPython refuses int() above 4300 digits.
_KEYPRESS_MAX_DIGITS = 6


def keychain_delay(magnitude: str) -> float:
    """Return the clamped delay, in seconds, for one numeric chain segment.

    This function is not upstream: see AGENTS.md.

    `isdigit()` is True for characters int() refuses - superscripts and circled
    digits such as '²' and '①' - so `int(magnitude)` raised ValueError out of
    async_play_media and left the rest of the chain unapplied. A digit run
    above CPython's 4300-digit conversion limit raised the same way.

    Both are handled by clamping the input before conversion and by treating
    an unconvertible segment as the maximum delay, which is what such a
    segment meant anyway. The delay is recognised before parsing, so a long
    run stays a delay instead of falling through and being sent to the TV as
    a key code.
    """
    try:
        value = int(magnitude[:_KEYPRESS_MAX_DIGITS])
    except ValueError:
        return KEYPRESS_MAX_DELAY
    return min(max(value / 1000, KEYPRESS_MIN_DELAY), KEYPRESS_MAX_DELAY)


def _covers_static_source(static: str, reported: str) -> bool:
    """Return True when a reported input name replaces a static source entry.

    This function is not upstream: see AGENTS.md.

    A generic entry such as "HDMI" is dropped once the TV reports its real
    inputs, so "HDMI 1" and "HDMI 2" do not sit next to a leftover "HDMI". The
    match is deliberately narrow: the reported name has to be the static name
    itself, or a numbered variant of it ("HDMI 1", "HDMI1"). A name that only
    shares the prefix - "TV Plus" against "TV" - is a different input, and
    dropping the static entry would leave select_source with no key fallback
    for the input that entry still switches to.
    """
    if reported == static:
        return True
    if not reported.startswith(static):
        return False
    return any(char.isdigit() for char in reported[len(static):])


def _resolve_source_name(source: object, candidates: Sequence[str]) -> str | None:
    """Return the candidate that `source` names, or None.

    This function is not upstream: see AGENTS.md.

    The exact name wins. Failing that, a trimmed case-insensitive match is
    accepted, so an automation that says "hdmi 1" switches to the input the
    TV reports as "HDMI 1" instead of raising source_unsupported.
    """
    if not isinstance(source, str):
        return None
    if source in candidates:
        return source
    wanted = source.strip().casefold()
    if not wanted:
        return None
    for candidate in candidates:
        if candidate.strip().casefold() == wanted:
            return candidate
    return None


# Entity service registered on this platform, so the lists can be refreshed
# without reloading the config entry.
SERVICE_REFRESH_LISTS = "refresh_lists"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SamsungTVConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Samsung TV from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities([SamsungTVDevice(coordinator)])

    # This branch is not upstream: see AGENTS.md. The lists were fetched once
    # at startup and never again, so an input plugged in later, or an app
    # installed while the TV was on, only appeared after Home Assistant
    # reloaded the entry.
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_REFRESH_LISTS, {}, "async_refresh_lists"
    )


class SamsungTVDevice(SamsungTVEntity, MediaPlayerEntity):
    """Representation of a Samsung TV."""

    _attr_source_list: list[str]
    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.TV

    def __init__(self, coordinator: SamsungTVDataUpdateCoordinator) -> None:
        """Initialize the Samsung device."""
        super().__init__(coordinator=coordinator)
        self._ssdp_rendering_control_location: str | None = (
            coordinator.config_entry.data.get(CONF_SSDP_RENDERING_CONTROL_LOCATION)
        )
        # Assume that the TV is in Play mode
        self._playing: bool = True

        self._attr_is_volume_muted: bool = False
        self._attr_source_list = list(SOURCES)
        self._app_list: dict[str, str] | None = None
        self._app_list_event: asyncio.Event = asyncio.Event()
        # Physical inputs reported by the TV itself, mapped to its own ids.
        self._sources: dict[str, str] | None = None
        self._sources_event: asyncio.Event = asyncio.Event()

        # This branch is not upstream: see AGENTS.md. The
        # `if _ssdp_rendering_control_location` that used to OR VOLUME_SET in
        # here was a no-op: SUPPORT_SAMSUNGTV already contains it.
        self._attr_supported_features = SUPPORT_SAMSUNGTV

        # What Home Assistant itself last asked the TV to switch to. The TV
        # never reports its active source, so this records our own commands
        # rather than reading the TV's state.
        self._last_source: str | None = None
        self._last_app: str | None = None
        self._was_on: bool | None = None

        self._dmr_device: DmrDevice | None = None
        self._upnp_server: AiohttpNotifyServer | None = None

    @property
    @override
    def supported_features(self) -> MediaPlayerEntityFeature:
        """Flag media player features that are supported."""
        # `turn_on` triggers are not yet registered during initialisation,
        # so this property needs to be dynamic.
        #
        # Wake-on-LAN is advertised too, not just the automation: a MAC is
        # enough to wake a Neo QLED, and without the flag the frontend hides
        # the power button for exactly the users this feature was written for.
        if self._turn_on_action or is_valid_mac(self._mac):
            return self._attr_supported_features | MediaPlayerEntityFeature.TURN_ON
        return self._attr_supported_features

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose what the TV reported, so automations do not have to guess.

        This property is not upstream: see AGENTS.md.

        `input_ids` and `app_ids` are the mappings the TV itself sent, so a
        script can switch by id. `last_source` and `last_app` record what
        Home Assistant asked for: the TV never reports which source is
        active or which app is running, so these are our own commands, not a
        read of the TV's state.
        """
        return {
            "input_ids": dict(self._sources or {}),
            "app_ids": dict(self._app_list or {}),
            "last_source": self._last_source,
            "last_app": self._last_app,
        }

    def _update_sources(self) -> None:
        self._attr_source_list = list(SOURCES)
        if self._sources:
            # Drop the generic entries the TV's own list already covers, so
            # "HDMI 1" and "HDMI 2" do not sit next to a leftover "HDMI". Only
            # an exact name or a numbered variant counts as covered; see
            # _covers_static_source.
            self._attr_source_list = [
                source
                for source in self._attr_source_list
                if not any(
                    _covers_static_source(source, name) for name in self._sources
                )
            ]
            self._attr_source_list.extend(self._sources)
        if app_list := self._app_list:
            # An app can share its name with a reported input, and select_source
            # checks inputs first. Appending a duplicate label would show the
            # same entry twice and leave the app unreachable.
            self._attr_source_list.extend(
                name for name in app_list if name not in self._attr_source_list
            )

    def _app_list_callback(self, app_list: dict[str, str]) -> None:
        """App list callback."""
        self._app_list = app_list
        self._update_sources()
        # The app ids are published as an attribute now, so a list arriving
        # after the entity was added has to be written out. During startup
        # the entity has no id yet and writing would raise.
        if self.entity_id:
            self.async_write_ha_state()
        self._app_list_event.set()

    @callback
    def _sources_callback(self, sources: dict[str, str]) -> None:
        """Input source list callback."""
        self._sources = sources
        self._update_sources()
        # The list can arrive after the entity is added, so the state has to be
        # written here. @callback only marks the function as safe to run in the
        # event loop, it does not publish anything.
        self.async_write_ha_state()
        self._sources_event.set()

    @callback
    def _event_callback(self, event: str, response: Any) -> None:
        """Handle an event the bridge does not know about.

        This method is not upstream: see AGENTS.md.

        Nothing here is validated against hardware yet. The point is to log
        what the TV actually sends, so the real event for the active source
        or the running app can be identified on a live TV instead of guessed
        at.
        """
        if event == ED_APPS_LAUNCH_EVENT:
            if app_id := parse_app_launch(response):
                self._last_app = app_id
                if self.entity_id:
                    self.async_write_ha_state()
            return
        LOGGER.debug(
            "TV %s sent an unhandled event %s: %r", self._host, event, response
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Run when entity about to be added to hass."""
        await super().async_added_to_hass()

        self._bridge.register_app_list_callback(self._app_list_callback)
        self._bridge.register_sources_callback(self._sources_callback)
        self._bridge.register_event_callback(self._event_callback)
        await self._async_extra_update()
        self.coordinator.async_extra_update = self._async_extra_update

        if self.coordinator.is_on:
            self._attr_state = MediaPlayerState.ON
            self._update_from_upnp()
        else:
            self._attr_state = MediaPlayerState.OFF

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Handle removal."""
        self.coordinator.async_extra_update = None
        await self._async_shutdown_dmr()

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Handle data update."""
        if self.coordinator.is_on:
            self._attr_state = MediaPlayerState.ON
            self._update_from_upnp()
        else:
            self._attr_state = MediaPlayerState.OFF
        self.async_write_ha_state()

    async def _async_extra_update(self) -> None:
        """Update state of device."""
        was_on = self._was_on
        self._was_on = self.coordinator.is_on

        if not self.coordinator.is_on:
            if self._dmr_device and self._dmr_device.is_subscribed:
                await self._dmr_device.async_unsubscribe_services()
            return

        if was_on is False:
            # This branch is not upstream: see AGENTS.md. The TV has just come
            # back on and both lists may have changed while it was off - an
            # input plugged in, an app installed. Clearing the events makes
            # the requests below run once, instead of on every poll.
            LOGGER.debug("TV %s came back on, refreshing its lists", self._host)
            self._app_list_event.clear()
            self._sources_event.clear()

        startup_tasks: list[asyncio.Task[Any]] = []

        if not self._app_list_event.is_set():
            startup_tasks.append(create_eager_task(self._async_startup_app_list()))

        if not self._sources_event.is_set():
            startup_tasks.append(create_eager_task(self._async_startup_sources()))

        if self._dmr_device and not self._dmr_device.is_subscribed:
            startup_tasks.append(create_eager_task(self._async_resubscribe_dmr()))
        if not self._dmr_device and self._ssdp_rendering_control_location:
            startup_tasks.append(create_eager_task(self._async_startup_dmr()))

        if startup_tasks:
            await asyncio.gather(*startup_tasks)

    @callback
    def _update_from_upnp(self) -> bool:
        # Upnp events can affect other attributes that we currently do not track
        # We want to avoid checking every attribute in 'async_write_ha_state' as we
        # currently only care about two attributes
        if (dmr_device := self._dmr_device) is None:
            return False

        has_updates = False

        if (
            volume_level := dmr_device.volume_level
        ) is not None and self._attr_volume_level != volume_level:
            self._attr_volume_level = volume_level
            has_updates = True

        if (
            is_muted := dmr_device.is_volume_muted
        ) is not None and self._attr_is_volume_muted != is_muted:
            self._attr_is_volume_muted = is_muted
            has_updates = True

        return has_updates

    async def _async_startup_app_list(self) -> None:
        await self._bridge.async_request_app_list()
        if self._app_list_event.is_set():
            # The try+wait_for is a bit expensive so we should try not to
            # enter it unless we have to (Python 3.11 will have zero cost try)
            return
        try:
            async with asyncio.timeout(APP_LIST_DELAY):
                await self._app_list_event.wait()
        except TimeoutError as err:
            # No need to try again
            self._app_list_event.set()
            LOGGER.debug("Failed to load app list from %s: %r", self._host, err)

    async def _async_startup_sources(self) -> None:
        """Ask the TV for its inputs and wait briefly for the answer."""
        await self._bridge.async_request_sources()
        if self._sources_event.is_set():
            return
        try:
            async with asyncio.timeout(SOURCE_LIST_DELAY):
                await self._sources_event.wait()
        except TimeoutError as err:
            # No need to try again: without the list we keep switching with
            # key codes, which is what every TV did before this existed.
            self._sources_event.set()
            LOGGER.debug("Failed to load source list from %s: %r", self._host, err)

    async def async_refresh_lists(self) -> None:
        """Ask the TV for its installed apps and physical inputs again.

        This method is not upstream: see AGENTS.md. It backs the
        `samsungtv_custom.refresh_lists` entity service, so a list that changed
        while the TV was on does not need an integration reload.
        """
        LOGGER.debug("Refreshing the app and source lists of %s", self._host)
        self._app_list_event.clear()
        self._sources_event.clear()
        await self._async_extra_update()

    async def _async_startup_dmr(self) -> None:
        assert self._ssdp_rendering_control_location is not None
        if self._dmr_device is None:
            session = async_get_clientsession(self.hass)
            upnp_requester = AiohttpSessionRequester(session)
            # Set non_strict to avoid invalid data sent by Samsung TV:
            # Got invalid value for <UpnpStateVariable(PlaybackStorageMedium, string)>:
            # NETWORK,NONE
            upnp_factory = UpnpFactory(upnp_requester, non_strict=True)
            upnp_device: UpnpDevice | None = None
            try:
                upnp_device = await upnp_factory.async_create_device(
                    self._ssdp_rendering_control_location
                )
            except (UpnpConnectionError, UpnpResponseError, UpnpXmlContentError) as err:
                LOGGER.debug("Unable to create Upnp DMR device: %r", err, exc_info=True)
                return
            _, event_ip = await async_get_local_ip(
                self._ssdp_rendering_control_location, self.hass.loop
            )
            source = (event_ip or "0.0.0.0", 0)
            self._upnp_server = AiohttpNotifyServer(
                requester=upnp_requester,
                source=source,
                callback_url=None,
                loop=self.hass.loop,
            )
            await self._upnp_server.async_start_server()
            self._dmr_device = DmrDevice(upnp_device, self._upnp_server.event_handler)

            try:
                self._dmr_device.on_event = self._on_upnp_event
                await self._dmr_device.async_subscribe_services(auto_resubscribe=True)
            except UpnpResponseError as err:
                # Device rejected subscription request. This is OK, variables
                # will be polled instead.
                LOGGER.debug("Device rejected subscription: %r", err)
            except UpnpError as err:
                # Don't leave the device half-constructed
                self._dmr_device.on_event = None
                self._dmr_device = None
                await self._upnp_server.async_stop_server()
                self._upnp_server = None
                LOGGER.debug("Error while subscribing during device connect: %r", err)
                raise

    async def _async_resubscribe_dmr(self) -> None:
        assert self._dmr_device
        try:
            await self._dmr_device.async_subscribe_services(auto_resubscribe=True)
        except UpnpCommunicationError as err:
            LOGGER.debug("Device rejected re-subscription: %r", err, exc_info=True)

    async def _async_shutdown_dmr(self) -> None:
        """Handle removal."""
        if (dmr_device := self._dmr_device) is not None:
            self._dmr_device = None
            dmr_device.on_event = None
            await dmr_device.async_unsubscribe_services()

        if (upnp_server := self._upnp_server) is not None:
            self._upnp_server = None
            await upnp_server.async_stop_server()

    def _on_upnp_event(
        self, service: UpnpService, state_variables: Sequence[UpnpStateVariable]
    ) -> None:
        """State variable(s) changed, let home-assistant know."""
        # Ensure the entity has been added to hass to avoid race condition
        if self._update_from_upnp() and self.entity_id:
            self.async_write_ha_state()

    async def _async_launch_app(self, app_id: str) -> None:
        """Send launch_app to the tv."""
        if self._bridge.power_off_in_progress:
            LOGGER.debug("TV is powering off, not sending launch_app command")
            return
        assert isinstance(self._bridge, SamsungTVWSBridge)
        await self._bridge.async_launch_app(app_id)

    async def _async_send_keys(self, keys: list[str]) -> None:
        """Send a key to the tv and handles exceptions."""
        assert keys
        if self._bridge.power_off_in_progress and keys[0] != "KEY_POWEROFF":
            LOGGER.debug("TV is powering off, not sending keys: %s", keys)
            return
        await self._bridge.async_send_keys(keys)

    async def _async_send_key_chain(self, key_chain: str) -> None:
        """Send a '+' separated key chain to the TV.

        A numeric segment is an explicit delay in milliseconds. Consecutive
        keys are separated automatically, because a TV that receives two keys
        at once drops one of them.

        Example: 'KEY_SOURCES+500+KEY_ENTER'
        """
        last_was_delay = True

        for this_key in key_chain.split("+"):
            this_key = this_key.strip()

            if not this_key:
                continue

            # A signed integer is a delay request too. `isdigit()` alone is
            # False for "-100", which then fell through to the key branch and
            # was sent to the TV as a key code - one it silently ignores - so
            # the chain ran with no delay where the author asked for one.
            magnitude = this_key.lstrip("+-")

            if magnitude.isdigit() and magnitude:
                await asyncio.sleep(keychain_delay(magnitude))
                last_was_delay = True
                continue

            if not last_was_delay:
                await asyncio.sleep(KEYPRESS_DEFAULT_DELAY)

            last_was_delay = False
            await self._async_send_keys([this_key])

    @override
    async def async_set_volume_level(self, volume: float) -> None:
        """Set volume level on the media player."""
        if (dmr_device := self._dmr_device) is None:
            LOGGER.warning("Upnp services are not available on %s", self._host)
            return
        try:
            await dmr_device.async_set_volume_level(volume)
        except UpnpActionResponseError as err:
            assert self._host
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="error_set_volume",
                translation_placeholders={"error": repr(err), "host": self._host},
            ) from err

    @override
    async def async_volume_up(self) -> None:
        """Volume up the media player."""
        await self._async_send_keys(["KEY_VOLUP"])

    @override
    async def async_volume_down(self) -> None:
        """Volume down media player."""
        await self._async_send_keys(["KEY_VOLDOWN"])

    @override
    async def async_mute_volume(self, mute: bool) -> None:
        """Send mute command."""
        await self._async_send_keys(["KEY_MUTE"])

    @override
    async def async_media_play_pause(self) -> None:
        """Simulate play pause media player."""
        if self._playing:
            await self.async_media_pause()
        else:
            await self.async_media_play()

    @override
    async def async_media_play(self) -> None:
        """Send play command."""
        self._playing = True
        await self._async_send_keys(["KEY_PLAY"])

    @override
    async def async_media_pause(self) -> None:
        """Send media pause command to media player."""
        self._playing = False
        await self._async_send_keys(["KEY_PAUSE"])

    @override
    async def async_media_next_track(self) -> None:
        """Send next track command."""
        await self._async_send_keys(["KEY_CHUP"])

    @override
    async def async_media_previous_track(self) -> None:
        """Send the previous track command."""
        await self._async_send_keys(["KEY_CHDOWN"])

    @override
    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Support changing a channel."""
        if media_type == MEDIA_TYPE_KEY:
            await self._async_send_key_chain(media_id)
            return

        if media_type == MediaType.APP:
            self._last_app = media_id
            await self._async_launch_app(media_id)
            return

        if media_type != MediaType.CHANNEL:
            LOGGER.error("Unsupported media type")
            return

        # media_id should only be a channel number
        try:
            cv.positive_int(media_id)
        except probatio.Invalid as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="media_id_invalid",
            ) from err

        await self._async_send_keys(
            keys=[f"KEY_{digit}" for digit in media_id] + ["KEY_ENTER"]
        )

    @override
    async def async_select_source(self, source: str) -> None:
        """Select input source."""
        # The TV's own list wins: it names the real inputs, and switching by id
        # is exact instead of cycling the next one.
        name = _resolve_source_name(
            source,
            [*(self._sources or {}), *(self._app_list or {}), *SOURCES],
        )

        if name is not None and self._sources and name in self._sources:
            self._last_source = name
            await self._bridge.async_select_source(self._sources[name])
            return

        if name is not None and self._app_list and name in self._app_list:
            self._last_app = name
            await self._async_launch_app(self._app_list[name])
            return

        if name is not None and name in SOURCES:
            self._last_source = name
            await self._async_send_keys([SOURCES[name]])
            return

        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="source_unsupported",
            translation_placeholders={
                "entity": self.entity_id,
                "source": source,
                "available": ", ".join(self._attr_source_list),
            },
        )
