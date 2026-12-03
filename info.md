# Home Assistant - SamsungTV Custom

Control Samsung TVs from Home Assistant, including the H and J series, which need the encrypted websocket on port 8000.

This is based on the `samsungtv` integration from `home-assistant/core`, adapted to the `samsungtv_custom` domain and
extended with **key chaining** — send a sequence of keys with explicit delays, so the TV follows a menu instead of
dropping keys sent too fast — plus **direct input switching** and **wake-on-LAN** on turn on.

**Rebuilt on the current protocol layer.** The previous base only spoke the legacy port and the plain websocket, so the
H and J series — a large slice of the 2021-onward range — had no working transport and failed silently. This one speaks
all three, including the encrypted websocket on port 8000 with PIN pairing.

**Nothing the TV sends can take the connection down.** The app list, the power state and the input list are parsed
defensively; a reply that cannot be read degrades to an empty list instead of killing the socket.

**Two entities per TV:** a `media_player` (power, volume, mute, transport, sources) and a `remote` (raw key commands with
repeat). Setup happens entirely in the UI, over DHCP, SSDP or zeroconf discovery.

**Lists that refresh themselves.** The app and input lists are re-read when the TV comes back on, and
`samsungtv_custom.refresh_lists` asks again on demand. The entity publishes the TV's own identifiers as `input_ids` and
`app_ids`, plus `last_source` and `last_app` for what Home Assistant last asked for.

**Requires Home Assistant 2026.11.0+ and Python 3.14.2+.** TV models from 2016 onwards.

Turning the TV on sends a **wake-on-LAN** packet when a usable MAC is known — Neo QLEDs wake from deep standby, despite
being commonly documented as ignoring those. If you attach a **turn on automation** to the TV as a device trigger, that
automation runs too, which is how an HDMI-CEC capable device or another hub joins in.

Please refer to the [readme](https://github.com/danalec/ha-samsungtv#readme) for setup, key chaining patterns and the full
list of features.

Credits
-------

Maintained by [danalec](https://github.com/danalec).

The protocol layer, config flow and entity model are taken from the official Home Assistant `samsungtv` integration, which
descends from [ha-samsungtv-custom](https://github.com/roberodin/ha-samsungtv-custom) by
[roberodin](https://github.com/roberodin) → [SamsungTV Tizen](https://github.com/jaruba/ha-samsungtv-tizen) by
[jaruba](https://github.com/jaruba) → [SamsungTV Smart](https://github.com/ollo69/ha-samsungtv-smart) by
[ollo69](https://github.com/ollo69).

Logo support in that lineage was based on [jaruba channel-logos](https://github.com/jaruba/channel-logos), developed with
the support of [Screwdgeh](https://github.com/Screwdgeh). Logos are not part of this component.
