"""Run the actual batch functions with RF mocks instead of the nRF hardware."""

import os
from pathlib import Path
import subprocess
import tempfile


FIRMWARE = Path(__file__).resolve().parents[1]
HF = FIRMWARE / "application/src/rfid/reader/hf"

MOCKS = r"""
#include <assert.h>
#include <string.h>
#include "mf1_toolbox.h"
#include "app_status.h"

#define APP_TIMER_CLOCK_FREQ 32768U
#define APP_TIMER_CONFIG_RTC_FREQUENCY 1U
#define RTC_MASK 0xffffffU
#define U32HTONL(value) __builtin_bswap32(value)
#define ARRAYLEN(array) (sizeof(array) / sizeof((array)[0]))
enum { T_REG = 1, T_UNAUTH = 2, T_HALT = 3, T_SCAN = 11, T_SELECT = 13,
       T_AUTH = 17, T_READ = 19, T_RESET = 23, T_FEED = 29 };
static uint32_t rtc;
static mf1_batch_stats_t previous_snapshot;
uint32_t app_timer_cnt_get(void) { return rtc; }
uint32_t app_timer_cnt_diff_compute(uint32_t to, uint32_t from) {
    return (to - from) & RTC_MASK;
}
static void advance_ticks(unsigned ticks) {
    assert(memcmp(mf1_toolbox_get_batch_stats(), &previous_snapshot,
                  sizeof(previous_snapshot)) == 0);
    rtc = (rtc + ticks) & RTC_MASK;
}

typedef struct {
    uint16_t cmd, status, length;
    uint8_t data[96];
} data_frame_tx_t;
static data_frame_tx_t frame;
data_frame_tx_t *data_frame_make(uint16_t cmd, uint16_t status,
                               uint16_t length, uint8_t *data) {
    assert(length <= sizeof(frame.data));
    frame.cmd = cmd; frame.status = status; frame.length = length;
    if (length) memcpy(frame.data, data, length);
    return &frame;
}

static picc_14a_tag_t tag;
static picc_14a_tag_t *p_tag_info = &tag;
static unsigned scans, selects, resets, auths, reads, feeds, unauths, halts;
static unsigned fail_select, fail_from, fail_scan;
static bool crypto_on, readable_b, read_error;
static uint8_t last_block, trailers[40];
static uint16_t timeout_ms;

uint16_t pcd_14a_reader_timeout_get(void) { return timeout_ms; }
void pcd_14a_reader_timeout_set(uint16_t value) { timeout_ms = value; }
uint8_t read_register_single(uint8_t address) {
    assert(address == Status2Reg);
    advance_ticks(T_REG);
    return crypto_on ? 0x08 : 0;
}
void pcd_14a_reader_fast_halt_tag(void) {
    assert(crypto_on); halts++; advance_ticks(T_HALT);
}
void pcd_14a_reader_mf1_unauth(void) {
    crypto_on = false; unauths++; advance_ticks(T_UNAUTH);
}
uint8_t pcd_14a_reader_scan_auto(picc_14a_tag_t *card) {
    assert(!crypto_on && timeout_ms == 25);
    scans++;
    advance_ticks(T_SCAN);
    card->uid = 42;
    return fail_scan ? STATUS_HF_TAG_NO : STATUS_HF_TAG_OK;
}
uint8_t pcd_14a_reader_fast_select(picc_14a_tag_t *card) {
    assert(!crypto_on && card->uid == 42 && timeout_ms == 25);
    selects++;
    advance_ticks(T_SELECT);
    return selects == fail_select || (fail_from && selects >= fail_from)
        ? STATUS_HF_TAG_NO : STATUS_HF_TAG_OK;
}
uint16_t pcd_14a_reader_mf1_auth(picc_14a_tag_t *card, uint8_t type,
                               uint8_t block, uint8_t *key) {
    assert(!crypto_on && card->uid == 42 && timeout_ms == 3);
    auths++;
    advance_ticks(T_AUTH);
    last_block = block;
    crypto_on = key[0] == (type == PICC_AUTHENT1A ? 1 : 101);
    return crypto_on ? STATUS_HF_TAG_OK : STATUS_MF_ERR_AUTH;
}
uint16_t pcd_14a_reader_mf1_read(uint8_t block, uint8_t *data) {
    assert(crypto_on && block == last_block && timeout_ms == 25);
    trailers[reads++] = block;
    advance_ticks(T_READ);
    memset(data, 0, 16);
    if (readable_b) memset(data + 10, 0xa7, 6);
    return read_error ? STATUS_HF_ERR_CRC : STATUS_HF_TAG_OK;
}
void mf1_toolbox_antenna_restart(void) {
    resets++; crypto_on = false; advance_ticks(T_RESET);
}
void mf1_toolbox_report_healthy(void) { feeds++; advance_ticks(T_FEED); }
"""

CASES = r"""
static mf1_toolbox_check_keys_of_sectors_in_t in;
static mf1_toolbox_check_keys_of_sectors_out_t out;
static mf1_key_t keys[3];

static void reset_case(void) {
    previous_snapshot = *mf1_toolbox_get_batch_stats();
    rtc = 0;
    scans = selects = resets = auths = reads = feeds = unauths = halts = 0;
    fail_select = fail_from = fail_scan = 0;
    crypto_on = readable_b = read_error = false;
    timeout_ms = 25;
    memset(&out, 0, sizeof(out));
    memset(keys, 0, sizeof(keys));
    keys[0].key[0] = 99; keys[1].key[0] = 1; keys[2].key[0] = 101;
    memset(&in.mask, 0xff, sizeof(in.mask));
    in.mask.b[0] = 0x3f;
    in.keys = keys; in.keys_len = 3;
}
static uint16_t run(void) {
    uint8_t input_keys = in.keys_len;
    uint16_t result = mf1_toolbox_check_keys_of_sectors(&in, &out);
    assert(timeout_ms == 25);
    const mf1_batch_stats_t *stats = mf1_toolbox_get_batch_stats();
    assert(stats->schema_version == 1 && stats->valid == 1 && stats->tick_hz == 16384);
    assert(stats->batch_id == previous_snapshot.batch_id + 1U && stats->batch_status == result);
    assert(stats->input_keys == input_keys && stats->unique_keys == in.keys_len);
    assert(stats->scan_count == scans && stats->scan_ticks == scans * T_SCAN);
    assert(stats->fast_select_count == selects && stats->fast_select_ticks == selects * T_SELECT);
    assert(stats->auth_count == auths && stats->auth_ticks == auths * T_AUTH);
    assert(stats->cleanup_count == unauths && stats->halt_count == halts);
    assert(stats->cleanup_ticks == unauths * (T_REG + T_UNAUTH) + halts * T_HALT);
    assert(stats->trailer_read_count == reads && stats->trailer_read_ticks == reads * T_READ);
    assert(stats->recovery_count == resets && stats->recovery_ticks == resets * T_RESET);
    assert(stats->auth_ok + stats->auth_fail == auths);
    uint32_t phases = stats->scan_ticks + stats->fast_select_ticks + stats->auth_ticks
                    + stats->cleanup_ticks + stats->trailer_read_ticks + stats->recovery_ticks;
    assert(stats->total_ticks == phases + feeds * T_FEED);
    return result;
}

static void check_wire(void) {
    mf1_batch_stats_t before = *mf1_toolbox_get_batch_stats();
    uint32_t words[24];
    memcpy(words, &before, sizeof(words));
    data_frame_tx_t *result = cmd_processor_mf1_get_batch_stats(2290, 0, 0, NULL);
    assert(result->cmd == 2290 && result->status == STATUS_SUCCESS && result->length == 96);
    for (unsigned i = 0; i < 24; i++) {
        uint8_t *p = &result->data[i * 4];
        uint32_t decoded = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16
                         | (uint32_t)p[2] << 8 | p[3];
        assert(decoded == words[i]);
    }
    uint8_t extra = 0;
    result = cmd_processor_mf1_get_batch_stats(2290, 0, 1, &extra);
    assert(result->status == STATUS_PAR_ERR && result->length == 0);
    assert(memcmp(&before, mf1_toolbox_get_batch_stats(), sizeof(before)) == 0);
}

int main(void) {
    assert(sizeof(out) == 490);
    assert(sizeof(mf1_batch_stats_t) == 96);
    assert(mf1_toolbox_get_batch_stats()->valid == 0);
    assert(mf1_toolbox_get_batch_stats()->schema_version == 1);
    assert(mf1_toolbox_get_batch_stats()->tick_hz == 16384);
    check_wire();
    reset_case();
    assert(run() == STATUS_HF_TAG_OK);
    assert(out.found.b[0] == 0xc0 && out.keys[0][0].key[0] == 1
           && out.keys[0][1].key[0] == 101);
    assert(scans == 1 && selects == 4 && auths == 5 && resets == 0);
    assert(feeds == 5 && unauths == 5 && reads == 1 && halts == 1);
    assert(mf1_toolbox_get_batch_stats()->auth_ok == 2
           && mf1_toolbox_get_batch_stats()->auth_fail == 3);
    check_wire();

    reset_case(); readable_b = true;
    assert(run() == STATUS_HF_TAG_OK && out.found.b[0] == 0xc0);
    assert(out.keys[0][1].key[0] == 0xa7 && auths == 2 && halts == 0);

    reset_case(); read_error = true;
    assert(run() == STATUS_HF_TAG_OK && out.keys[0][1].key[0] == 101);
    assert(scans == 1 && resets == 0);

    reset_case(); in.mask.b[0] = 0xbf;
    assert(run() == STATUS_HF_TAG_OK && out.found.b[0] == 0x40 && reads == 0);

    reset_case(); memset(&in.mask, 0xff, sizeof(in.mask));
    assert(run() == STATUS_HF_TAG_OK && scans == 0 && auths == 0);
    for (unsigned i = 0; i < 10; i++) assert(out.found.b[i] == 0);

    reset_case(); memset(&in.mask, 0, sizeof(in.mask));
    assert(run() == STATUS_HF_TAG_OK && reads == 40);
    assert(scans == 1 && selects == 199 && auths == 200 && resets == 0);
    assert(halts == 79);
    for (unsigned i = 0; i < 40; i++)
        assert(trailers[i] == (i < 32 ? i * 4 + 3 : i * 16 - 369));
    for (unsigned i = 0; i < 10; i++) assert(out.found.b[i] == 0xff);

    reset_case(); fail_select = 1;
    assert(run() == STATUS_HF_TAG_OK && out.found.b[0] == 0xc0);
    assert(scans == 1 && selects == 5 && resets == 1);
    assert(mf1_toolbox_get_batch_stats()->select_failures == 1);

    reset_case(); fail_from = 1;
    assert(run() == STATUS_HF_TAG_NO && out.found.b[0] == 0);
    assert(auths == 1 && selects == 2 && resets == 1);
    assert(mf1_toolbox_get_batch_stats()->select_failures == 2);

    reset_case(); fail_from = 2;
    assert(run() == STATUS_HF_TAG_NO && out.found.b[0] == 0x80);
    assert(out.keys[0][0].key[0] == 1 && out.keys[0][1].key[0] == 0);
    assert(scans == 1 && selects == 3 && resets == 1 && auths == 2);
    assert(mf1_toolbox_get_batch_stats()->select_failures == 2);
    check_wire();

    reset_case(); fail_scan = 1;
    assert(run() == STATUS_HF_TAG_NO && auths == 0 && selects == 0);
    check_wire();

    reset_case(); keys[2] = keys[1];
    assert(run() == STATUS_HF_TAG_OK && out.found.b[0] == 0x80);
    assert(mf1_toolbox_get_batch_stats()->input_keys == 3
           && mf1_toolbox_get_batch_stats()->unique_keys == 2);

    reset_case(); rtc = RTC_MASK - 10;
    assert(run() == STATUS_HF_TAG_OK);
    check_wire();

    m_last_batch_stats.batch_id = UINT32_MAX;
    reset_case(); memset(&in.mask, 0xff, sizeof(in.mask));
    assert(run() == STATUS_HF_TAG_OK && mf1_toolbox_get_batch_stats()->batch_id == 0);
    return 0;
}
"""


def main():
    source = (HF / "mf1_toolbox.c").read_text()
    start = source.index("static mf1_batch_stats_t m_batch_stats;")
    end = source.index("\n/**", start)
    commands = (FIRMWARE / "application/src/app_cmd.c").read_text()
    handler_start = commands.index("static data_frame_tx_t *cmd_processor_mf1_get_batch_stats(")
    handler_end = commands.index("\nstatic ", handler_start + 1)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "netdata.h").write_text("#define PACKED __attribute__((packed))\n")
        (root / "rc522.h").write_text(
            "#pragma once\n#include <stdint.h>\n"
            "#define PICC_AUTHENT1A 0x60\n#define PICC_AUTHENT1B 0x61\n"
            "#define Status2Reg 0x08\n"
            "typedef struct { uint8_t uid; } picc_14a_tag_t;\n"
        )
        test = root / "batch.c"
        test.write_text(MOCKS + source[start:end] + commands[handler_start:handler_end] + CASES)
        binary = root / "batch-test"
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
             "-I", str(root), "-I", str(HF), "-I", str(FIRMWARE / "application/src"),
             str(test), "-o", str(binary)], check=True,
        )
        subprocess.run([str(binary)], check=True)
    print("MIFARE batch: RF behavior, timing counts, snapshots, early exits and wire format passed")


if __name__ == "__main__":
    main()
