# custom_components

## Overview

Home Assistant's integration root for this repository. It holds exactly one package, `samsungtv_custom`, which is the
unit HACS installs: the directory path must match the `domain` in that package's `manifest.json`. There is no code at
this level and nothing here is importable on its own; `custom_components` is only a namespace directory.

A dev install copies or symlinks `custom_components/samsungtv_custom/` into `<config>/custom_components/samsungtv_custom/`.
The package contract travels with it, because `samsungtv_custom/EGM.md` sits inside that directory and every link in it is
package-relative. This file and the repository blueprint above it exist only in the repository; neither is installed.

## Subdirectories & Boundaries

- samsungtv_custom: [./samsungtv_custom/EGM.md](./samsungtv_custom/EGM.md) - the whole integration: entry lifecycle, bridge (legacy/websocket/encrypted), coordinator, `media_player` and `remote` entities, config flow, device triggers, diagnostics, translations.
