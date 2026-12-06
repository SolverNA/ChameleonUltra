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
    return crypto_on ? 0x08 : 0;
}
void pcd_14a_reader_fast_halt_tag(void) { assert(crypto_on); halts++; }
void pcd_14a_reader_mf1_unauth(void) { crypto_on = false; unauths++; }
uint8_t pcd_14a_reader_scan_auto(picc_14a_tag_t *card) {
    assert(!crypto_on && timeout_ms == 25);
    scans++;
    card->uid = 42;
    return fail_scan ? STATUS_HF_TAG_NO : STATUS_HF_TAG_OK;
}
uint8_t pcd_14a_reader_fast_select(picc_14a_tag_t *card) {
    assert(!crypto_on && card->uid == 42 && timeout_ms == 25);
    selects++;
    return selects == fail_select || (fail_from && selects >= fail_from)
        ? STATUS_HF_TAG_NO : STATUS_HF_TAG_OK;
}
uint16_t pcd_14a_reader_mf1_auth(picc_14a_tag_t *card, uint8_t type,
                               uint8_t block, uint8_t *key) {
    assert(!crypto_on && card->uid == 42 && timeout_ms == 6);
    auths++;
    last_block = block;
    crypto_on = key[0] == (type == PICC_AUTHENT1A ? 1 : 101);
    return crypto_on ? STATUS_HF_TAG_OK : STATUS_MF_ERR_AUTH;
}
uint16_t pcd_14a_reader_mf1_read(uint8_t block, uint8_t *data) {
    assert(crypto_on && block == last_block && timeout_ms == 25);
    trailers[reads++] = block;
    memset(data, 0, 16);
    if (readable_b) memset(data + 10, 0xa7, 6);
    return read_error ? STATUS_HF_ERR_CRC : STATUS_HF_TAG_OK;
}
void mf1_toolbox_antenna_restart(void) { resets++; crypto_on = false; }
void mf1_toolbox_report_healthy(void) { feeds++; }
"""

CASES = r"""
static mf1_toolbox_check_keys_of_sectors_in_t in;
static mf1_toolbox_check_keys_of_sectors_out_t out;
static mf1_key_t keys[3];

static void reset_case(void) {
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
    uint16_t result = mf1_toolbox_check_keys_of_sectors(&in, &out);
    assert(timeout_ms == 25);
    return result;
}

int main(void) {
    assert(sizeof(out) == 490);
    reset_case();
    assert(run() == STATUS_HF_TAG_OK);
    assert(out.found.b[0] == 0xc0 && out.keys[0][0].key[0] == 1
           && out.keys[0][1].key[0] == 101);
    assert(scans == 1 && selects == 4 && auths == 5 && resets == 0);
    assert(feeds == 5 && unauths == 5 && reads == 1 && halts == 1);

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

    reset_case(); fail_from = 2;
    assert(run() == STATUS_HF_TAG_NO && out.found.b[0] == 0x80);
    assert(out.keys[0][0].key[0] == 1 && out.keys[0][1].key[0] == 0);
    assert(scans == 1 && selects == 3 && resets == 1 && auths == 2);

    reset_case(); fail_scan = 1;
    assert(run() == STATUS_HF_TAG_NO && auths == 0 && selects == 0);
    return 0;
}
"""


def main():
    source = (HF / "mf1_toolbox.c").read_text()
    start = source.index("static uint16_t auth_key_use_522_hw_fast(")
    end = source.index("\n/**", start)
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
        test.write_text(MOCKS + source[start:end] + CASES)
        binary = root / "batch-test"
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
             "-I", str(root), "-I", str(HF), "-I", str(FIRMWARE / "application/src"),
             str(test), "-o", str(binary)], check=True,
        )
        subprocess.run([str(binary)], check=True)
    print("MIFARE batch: masks, 4K geometry, Crypto1 session and recovery checks passed")


if __name__ == "__main__":
    main()
