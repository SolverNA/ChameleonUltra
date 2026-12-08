"""Exercise the actual legacy/read reset and HF preparation paths without hardware."""
import os
from pathlib import Path
import subprocess
import tempfile

FIRMWARE = Path(__file__).resolve().parents[1]
HF = FIRMWARE / "application/src/rfid/reader/hf"

MOCKS = r"""
#include <assert.h>
#include <stdbool.h>
#include "rc522.h"
#include "data_cmd.h"
#include "utils/dataframe.h"

enum { WAIT = 0x10000, ANTENNA_OFF = 0x20000, ANTENNA_ON = 0x30000 };
static bool m_reader_is_init = true, reader_allowed = true;
static unsigned trace[16], trace_count;
static data_frame_tx_t blocked = {0};
static void record(unsigned event) {
    assert(trace_count < sizeof(trace) / sizeof(trace[0]));
    trace[trace_count++] = event;
}
void write_register_single(uint8_t reg, uint8_t value) { record((reg << 8) | value); }
void bsp_delay_ms(uint16_t ms) { record(WAIT | ms); }
void pcd_14a_reader_antenna_off(void) { record(ANTENNA_OFF); }
void pcd_14a_reader_antenna_on(void) { record(ANTENNA_ON); }
static data_frame_tx_t *before_reader_run(uint16_t cmd, uint16_t status,
                                         uint16_t length, uint8_t *data) {
    (void)cmd; (void)status; (void)length; (void)data;
    return reader_allowed ? NULL : &blocked;
}
"""

CASES = r"""
static void expect_trace(bool post_wait, bool rf_on) {
    const unsigned prefix[] = {
        (CommandReg << 8) | PCD_IDLE, (CommandReg << 8) | PCD_RESET,
        WAIT | 10, ANTENNA_OFF, TModeReg << 8,
        (TxAutoReg << 8) | 0x40, (ModeReg << 8) | 0x3D
    };
    unsigned n = sizeof(prefix) / sizeof(prefix[0]);
    assert(trace_count == n + post_wait + 2 * rf_on);
    for (unsigned i = 0; i < n; i++) assert(trace[i] == prefix[i]);
    if (post_wait) assert(trace[n++] == (WAIT | 10));
    if (rf_on) {
        assert(trace[n++] == ANTENNA_ON);
        assert(trace[n++] == (WAIT | 8));
    }
    trace_count = 0;
}
int main(void) {
    pcd_14a_reader_reset();
    expect_trace(true, false);
    pcd_14a_reader_reset_for_mf1_read();
    expect_trace(false, false);
    m_reader_is_init = false;
    pcd_14a_reader_reset();
    pcd_14a_reader_reset_for_mf1_read();
    assert(trace_count == 0);
    m_reader_is_init = true;
    /* Only command 2008 may skip the post-configuration wait. */
    for (uint32_t cmd = 0; cmd <= UINT16_MAX; cmd++) {
        assert(before_hf_reader_run(cmd, 0, 0, NULL) == NULL);
        expect_trace(cmd != DATA_CMD_MF1_READ_ONE_BLOCK, true);
    }
    reader_allowed = false;
    assert(before_hf_reader_run(DATA_CMD_MF1_READ_ONE_BLOCK, 0, 0, NULL) == &blocked);
    assert(trace_count == 0);
    return 0;
}
"""


def main():
    source = (HF / "rc522.c").read_text()
    start = source.index("static void pcd_14a_reader_reset_internal(")
    reset = source[start:source.index("\n/**", start)]
    source = (FIRMWARE / "application/src/app_cmd.c").read_text()
    start = source.index("static data_frame_tx_t *before_hf_reader_run(")
    hook = source[start:source.index("\n/**", start)]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "netdata.h").write_text("#define PACKED __attribute__((packed))\n")
        (root / "cmsis_gcc.h").touch()
        test = root / "read-reset.c"
        test.write_text(MOCKS + reset + hook + CASES)
        binary = root / "read-reset-test"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
            "-I", str(root), "-I", str(HF), "-I", str(FIRMWARE / "application/src"),
            str(test), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
    print("Read reset: register order, startup/RF waits, legacy callers and mode guard passed")


if __name__ == "__main__":
    main()
