**English** · [Русский](README.ru.md)

# Chameleon Ultra: fork status

A fork of the [official ChameleonUltra project](https://github.com/RfidResearchGroup/ChameleonUltra).
The main working branch, `perf/reader-pipeline`, explores ordinary, read-only
Classic 1K reads with **supplied, already known keys**. The battery display fix is separate.
Original base: `5c99d4a39b424cc67ae82bbcfc8ba5ec8f69bf9c`.
The official project structure and license are preserved.

## Tested versions and candidates

| Stage | Status | Validation limits |
|---|---|---|
| [V9: release and plugin](https://github.com/SolverNA/ChameleonUltra/releases/tag/reader-v9) | **Published, tested** | USB and Linux BLE; batch format 1. Not verified on iPhone |
| V10 — `edc75dc` | **Source checkpoint, USB tested** | USB dispatch reordering; no measurable speed gain |
| V11 — `c8dfc6b` | **Latest hardware-tested version** | Formats 1/2, USB and Linux BLE; one card |
| V12 — `be0890d` | **Candidate: built, not flashed** | BLE settings and diagnostics; hardware validation pending |
| Battery display — `7063ee5` | **Separate candidate: built, not flashed** | Selfcheck, independent review and Ultra APP-only build passed; not hardware-tested |
| [ADC readiness — `d35e62a`](https://github.com/SolverNA/ChameleonUltra/tree/fix/battery-adc-readiness) | **Separate candidate: tested and built, not flashed** | Based on official `65b5e61`; focused host checks, independent review and Ultra/Lite builds passed |
| [Cooperative ADC wait — `b4b6fac`](https://github.com/SolverNA/ChameleonUltra/tree/fix/battery-display-wait) | **Separate candidate: tested and built, not flashed** | Extends `d35e62a`; focused host checks, independent review and Ultra/Lite builds passed |
| [Cooperative initial animation — `8f683a7`](https://github.com/SolverNA/ChameleonUltra/tree/fix/battery-display-animation) | **Separate candidate: tested and built, not flashed** | Extends `b4b6fac`; focused host checks, independent review and Ultra/Lite builds passed |

Full 64-block read times below are from one run per mode and transport:

| Version and mode | USB, s | Linux BLE, s |
|---|---:|---:|
| V9, batches of 4 | 1.786 | 2.396 |
| V11, format 2, batches of 4 | 0.651 | 1.441 |
| V11, format 2, batches of 32 | — | 0.688 |

Read data matched a fresh 1024-byte reference; device mode, slot and 21 settings
records were preserved. These measurements do not establish results on iPhone or other cards.
See the [history](benchmarks/history.json), `versions` → V9–V11, for methodology,
other measurements and limits.

## Match the plugin to the firmware

**The current [Lua source](software/plugins/known-key-batch-read.lua) and
[importable JSON](software/plugins/known-key-batch-read.plugin.json) require V11+**
and format 2. The plugin published with V9 uses format 1 and remains the option
for V9. These plugins do not require a GUI update.
Updated plugin messages are English first, with Russian on the second line; released artifacts retain their original language.

Keys come from a complete saved Classic 1K card with known A/B keys for every sector.
The plugin reads four blocks per batch and checks card identity before and after the read.
If A fails, it tries only the supplied B key for that block. It creates a new saved
card only after all 64 blocks have been read. Reader mode must be enabled beforehand:
GUI Stop terminates Lua immediately, so the plugin leaves mode and slot unchanged
and does not retry timed-out requests.
The plugin itself on iPhone and forced B fallback have not been hardware-tested.
GUI debug logs may contain keys and card data; do not publish them.

## Separate battery fixes

### ADC readiness on the newer official base

The [ADC readiness fix](https://github.com/SolverNA/ChameleonUltra/tree/fix/battery-adc-readiness)
is one independent commit, `d35e62a`, on official base `65b5e61`.
It separates a completed ADC measurement from its percentage value, so a valid 0%
reading no longer keeps the battery display waiting. The existing health display,
zero-LED formula and two-sample low-battery shutdown with a 1-second recheck are preserved.
Focused actual-C checks and application builds passed for Ultra and Lite; independent
review found no blockers. The first-measurement wait and animation delays still block.
This fix is **not hardware-tested, flashed or integrated** into `perf/reader-pipeline`.
[Ultra APP-only preview and validation metadata](https://github.com/SolverNA/ChameleonUltra/releases/tag/battery-adc-readiness-preview)
are available. The preview uses the official upstream base plus this isolated fix;
custom reader-pipeline changes remain separate.

### Cooperative wait for the first ADC measurement

The [follow-up fix](https://github.com/SolverNA/ChameleonUltra/tree/fix/battery-display-wait)
at `b4b6fac` returns control to the main loop while waiting for the first sample.
It uses existing RTC processing for 100 ms red/off phases, defers ordinary sleep
until the measurement, and protects low-battery shutdown against timer-restart races.
Health/fill/close and PWM waits remain blocking. The existing ordinary 4-second
sleep can end the logical 5-second hold early on battery power.
[Ultra APP-only preview and validation metadata](https://github.com/SolverNA/ChameleonUltra/releases/tag/battery-display-wait-preview)
are published separately; this fix is **not hardware-tested, flashed or integrated** into the pipeline.

### Cooperative initial animation

The [next fix](https://github.com/SolverNA/ChameleonUltra/tree/fix/battery-display-animation)
at `8f683a7` also moves LED fill and health blinks to the existing RTC/main loop.
Nominal 50/180/140 ms phases, zero-LED behavior, final-frame hold timing and consumed
button cancellation are preserved. Ordinary sleep waits for all initial phases;
low-battery shutdown retains priority. Closing, shared startup and PWM still block.
[Ultra APP-only preview and validation metadata](https://github.com/SolverNA/ChameleonUltra/releases/tag/battery-display-animation-preview)
are published separately; this fix is **not hardware-tested, flashed or integrated** into the pipeline.

### Earlier display prototype

Branch `fix/battery-display-standalone` starts from the clean original base `5c99d4a`:
source `7063ee5`, validation notes `87d624c`. It contains a port of the initial
fix `6bff776` and protects LED ownership when an external field appears. The fix is
**not integrated** into `perf/reader-pipeline` and has **not been flashed**.

The display no longer waits in a loop for the first ADC result or uses delays
between animation steps. A 0% reading is valid. The existing PWM stop wait remains.
Newer upstream `65b5e613e94f0f2cfda3d8b0978b94c547ee4970` has a different
battery-health UI and shutdown behavior. The fix is **not yet adapted** to that base;
it must not be ported wholesale.

## Repository map

| Path | Contents |
|---|---|
| [firmware/](firmware/) | Firmware, build files and host C checks |
| [software/](software/) | Official CLI and GUI plugins |
| [tools/reader/](tools/reader/) | Measurement and build utilities |
| [benchmarks/history.json](benchmarks/history.json) | Detailed version, measurement and decision history |
| [hardware/](hardware/), [resource/](resource/) | Hardware materials and project resources |
| [docs/](docs/) | Pointer to the official documentation |

[benchmark_dump.py](tools/reader/benchmark_dump.py) and
[benchmark_batch.py](tools/reader/benchmark_batch.py) measure ordinary reads with
supplied keys; their JSON output excludes card data and keys.
User documentation: [official Wiki](https://github.com/RfidResearchGroup/ChameleonUltra/wiki).

## History and future upstream PRs

Earlier stages V1–V8, the rejected GUI experiment, the V2 rollback, source commits,
limits and deferred decisions remain in the [history](benchmarks/history.json)
(`versions`, `shared_decisions`, `pending`), existing commits,
[tags](https://github.com/SolverNA/ChameleonUltra/tags) and
[releases](https://github.com/SolverNA/ChameleonUltra/releases).
Earlier build details and validation are preserved in the
[README at checkpoint 411f9d8](https://github.com/SolverNA/ChameleonUltra/blob/411f9d86665a6a83557e65d35147b06ed67872e6/README.md);
the build script is [tools/reader/build.sh](tools/reader/build.sh).
The immutable [benchmarks/history.json](benchmarks/history.json) archive retains its original languages, including Russian.
It contains earlier plans and intermediate states; current status is listed above.
A history entry does not imply that a change is ready to port.

For future upstream review: **one fix per branch**, the original project structure,
and explicit validation results and limits. Research READMEs, history and artifacts
are not required parts of a firmware PR. Compatibility with current upstream must
be assessed separately; the current branches are not declared PR-ready.
**No upstream PR has been submitted.**

The fork's main branch is `perf/reader-pipeline`; `reader-speed` preserves an earlier stage.
Individual change branches remain available for review and future PRs.
Branches, tags and history are retained without rewriting.
