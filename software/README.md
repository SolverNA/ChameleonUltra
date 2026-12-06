# Chameleon Ultra CLI

UV is used for package management. Please consider using uv too. https://docs.astral.sh/uv/

## Experimental Classic 1K GUI plugin

An iPhone comparison reported 21 seconds for the native GUI and 27 seconds for
this plugin. Timing boundaries are still being confirmed; the plugin is not a
demonstrated improvement over the native GUI. The single-block key-check path
uses more BLE command round trips than the GUI's batch-sector key-check path.

Import `plugins/fast-classic-read.plugin.json` in ChameleonUltraGUI under **Tools → Plugins**.
Import your six-byte-key dictionary under **Saved Cards**, connect the Ultra, place
your MIFARE Classic 1K card on it, then run **Fast Classic 1K Read**. The plugin
uses the stock firmware's batch command 2015 and saves a new card only after all
64 blocks have been read. It does not write to the physical card or emulator slots.
Both sector keys must be available in the selected dictionary, except readable
Key B values, which are recovered from sector trailers. Mini, 2K and 4K cards are
outside this plugin's scope; SAK 08 alone cannot distinguish every 1K/2K variant.

The importable JSON contains `fast-classic-read.lua` verbatim as `data.code`.
Run the small simulated-device checks from the repository root with
`lua software/plugins/test_fast_classic_read.lua`. These do not replace testing
the plugin inside the iOS GUI.

On one Classic 1K card with a 22-key dictionary and stock firmware
`v2.2.0-64-g5c99d4a`, the exact Lua source completed a full read over Linux BLE
in 24.83 seconds. All 1024 bytes, with recovered trailer keys restored, matched
the stock reader. This used a Lua 5.5 hardware bridge, not the iOS runtime.
