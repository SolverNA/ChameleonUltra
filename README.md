![logo](docs/images/ultra-logo.png)

![ultra picture](docs/images/ultra-overview.png)

# ChameleonUltra Authorized Distributors

Lyon, France: [Lab401](https://lab401.com/)

Santa Ana, United States: [Hackerwarehouse](https://hackerwarehouse.com/)

Hastings, UK: [KSEC](https://labs.ksec.co.uk/product/proxgrind-chameleon-ultra/)

Montreal, Canada: [TechSecurityTools](https://techsecuritytools.com/product/chameleon-ultra/)

Shenzhen, China: [Sneaktechnology](https://sneaktechnology.com)

Guangdong, China: [MTools Tec](https://shop.mtoolstec.com/)

Lazada One, Singapore: [Aliexpress by RRG](https://proxgrind.aliexpress.com/store/1101312023)

# What is it and how to use ?

Read the [available documentation](https://github.com/RfidResearchGroup/ChameleonUltra/wiki).

## Experimental batch key-check optimization

This branch starts from stock firmware `v2.2.0-64-g5c99d4a`. Command 2012 keeps
its existing protocol and uses cached-UID selection between key attempts instead
of resetting the reader after every failed authentication. Hardware Crypto1 is
retained for sector-trailer reads. If selection fails, the reader is reset and
the original UID is selected again. Only the batch hardware-authentication command
uses a shorter, experimental 3 ms timeout. The previous timeout is restored before
selection or block reading. Timing must be checked on the actual card; this is not
yet a compatibility claim for every Classic implementation.

RF waits use elapsed RTC ticks rather than the BSP counter, which advances every
10 ms. Completed responses and explicit authentication errors end the wait
immediately. The earlier 6 ms build using the BSP counter was rejected after a
hardware run missed one key and the device was returned to the validated build.

With the validated 6 ms RTC build, single-authentication calibration on one test
card covered all 16 sectors three times over each of USB and BLE: all 48 successful
calls per transport took 34–35 ticks (2.075–2.136 ms), and all 48 deliberately wrong
calls took 99–100 ticks. The new 3 ms candidate gives a 49-tick deadline at 16384 Hz,
14 ticks above the observed maximum complete successful call. Those call timings
and the inner wait use different boundaries; this is not a general card timing
guarantee. Subsequent 3 ms USB/BLE batch checks recovered all 32 keys on this card,
and full 1024-byte dumps matched the earlier validated 6 ms build.

Both RF wait variants re-read IRQ once when the clock expires without a sampled
completion. This avoids falsely declaring timeout when an interrupt runs between
the initial IRQ read and the RTC read. It does not restart the wait or alter error
handling and Crypto1 cleanup flags.

On that 3 ms build, 64 USB selection probes after successful authentication had
a median of 462 ticks (28.198 ms), with 56 taking at least 25 ms. In contrast,
64 BLE probes after failed authentication took 50–51 ticks (3.052–3.113 ms), with
none reaching 25 ms. The TX-only path could return during TxWait before encrypted
HALT was transmitted. Both transfer variants now wait for TxIRq or an explicit
error through the existing cleanup path, bounded by the default 25 ms independently
of a raw command's RX timeout. Byte-aligned and partial-bit no-response calls avoid
RX FIFO reads and accept a NULL output length. This fix has host coverage only;
its effect on device timing and card compatibility still requires measurement.

Run the focused host checks with `python3 firmware/tests/test_mf1_batch.py` and
`python3 firmware/tests/test_rc522_wait.py`.
They cover masks, 4K addressing, Crypto1 session preservation, failed selection,
partial results after card loss, RTC wrap, deadlines, and explicit error responses.
Actual performance and card compatibility still require hardware measurements;
the patch does not change the block-reading protocol.

### Last-batch timing snapshot

Experimental GET command `2290` (`MF1_GET_BATCH_STATS`) accepts an empty request
and returns status `SUCCESS` with 96 bytes: 24 big-endian `uint32` fields in this order:

```text
schema_version, valid, batch_id, tick_hz, batch_status, input_keys, unique_keys, total_ticks,
scan_count, scan_ticks, fast_select_count, fast_select_ticks, auth_count, auth_ticks,
cleanup_count, cleanup_ticks, trailer_read_count, trailer_read_ticks, recovery_count, recovery_ticks,
auth_ok, auth_fail, halt_count, select_failures
```

Schema is 1. Before the first batch, `valid` is 0. Each completed batch toolbox
invocation by command 2012, including an early failure, replaces the snapshot and increments `batch_id` modulo
2^32. GET does not clear it or touch RF, slots or settings. Snapshots contain no
keys, UID or nonces. The existing command 2012 response remains unchanged.

Ticks use the configured app RTC frequency (`tick_hz`, currently 16384 Hz).
Phase intervals do not overlap: cleanup covers HALT/unauth; recovery covers only
antenna restart, with retry selection counted under fast_select. `total_ticks`
covers the toolbox function, including deduplication and watchdog/log processing,
but excludes the RF before/after hooks and USB/BLE response delivery. RTC differences
require a batch shorter than one 24-bit wrap (1024 seconds at the current frequency).
Host checks verify accounting and wrap behavior; profiling overhead and hardware
timings still require a device measurement.

# Compatible applications

* [ChameleonUltraGUI](https://github.com/GameTec-live/ChameleonUltraGUI)
* [MTools BLE](https://github.com/RfidResearchGroup/ChameleonUltra/wiki/mtoolsble)
* [Mifare Chameleon Tool (iOS only, Beta)](https://apps.apple.com/it/app/mifare-chameleon-tool/id6761231484)
* [Chameleon Ultra (Sailfish OS only)](https://sailfishos-chum.github.io/apps/harbour-chameleon-ultra)

# Videos

*Beware some of the instructions might have changed since recording, check the current documentation when in doubt!*

* [Downloading and compiling the official CLI](https://www.youtube.com/watch?v=VGpAeitNXH0)
* [Downloading ChameleonUltraGUI](https://www.youtube.com/watch?v=rHH7iqbX3nY)
* [ChameleonUltraGUI features overview](https://www.youtube.com/watch?v=YqE8wyVSse4)
* [Using ChameleonUltraGUI and the Chameleon Ultra](https://www.youtube.com/watch?v=9jtKNJ5-kVY)
* [MTools BLE - How to clone a card with ChameleonUltra](https://youtu.be/IvH-xtdW1Wk?si=4exqgAAeJ-kxU3aN)

# Official channels

Where do you find the community?
* [RFID Hacking community discord server](https://t.ly/d4_C)
  * Software/chameleon-dev for firmware and clients development discussions
  * Devices/chameleon-ultra for usage discussions
* [GameTec_live discord server](https://discord.gg/DJ2A4wxncK)

Other notable projects:
* [Fantasi](https://fantasi.cloud)
  * [Discord](https://fantasi.cloud/discord)
* [chameleon-ultra.js](https://github.com/taichunmin/chameleon-ultra.js/) 

###### Searching for the docs repo? Find it [here](https://github.com/RfidResearchGroup/ChameleonUltraDocs)
