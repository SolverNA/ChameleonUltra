"""Compile the actual bounded batch parser, dispatcher, handlers and frame builder."""
import os
from pathlib import Path
import subprocess
import tempfile

FW = Path(__file__).resolve().parents[1]
SRC = FW / "application/src"


def function(source, name):
    start = source.index(name + "(")
    start = source.rfind("\n", 0, start) + 1
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end] + "\n"


MOCKS = r'''
#include <assert.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include "app_cmd.h"
#include "app_status.h"
#include "data_cmd.h"
#include "netdata.h"
#define ARRAY_SIZE(x) ((int)(sizeof(x) / sizeof((x)[0])))
#define NRF_LOG_ERROR(...) ((void)0)
#define NRF_LOG_INFO(...) ((void)0)
#define APP_FW_VER_MAJOR 2
#define APP_FW_VER_MINOR 2
#define DEVICE_MODE_READER 1
static unsigned auth_calls, read_calls, sends, calls, events[128], event_count;
static unsigned failure_block = 255, before_failure, after_failure, fault;
static int get_device_mode(void) { return DEVICE_MODE_READER; }
static uint8_t hw_get_device_type(void) { return 1; }
static uint8_t tag_emulation_get_slot(void) { return 3; }
static uint8_t auth_key_use_522_hw(uint8_t block, uint8_t type, uint8_t *key) {
    assert(type == 0x60 || type == 0x61); assert(key != NULL); auth_calls++;
    return block == failure_block ? STATUS_MF_ERR_AUTH : STATUS_HF_TAG_OK;
}
static uint8_t pcd_14a_reader_mf1_read(uint8_t block, uint8_t *out) {
    read_calls++; memset(out, block, 16); return STATUS_HF_TAG_OK;
}
static netdata_frame_raw_t m_netdata_frame_tx_buf;
static data_frame_tx_t m_frame_tx_buf_info = { .buffer = (uint8_t *)&m_netdata_frame_tx_buf };
'''

HOOKS = r'''
static data_frame_tx_t *before_hf_reader_run(uint16_t cmd, uint16_t status, uint16_t length, uint8_t *data) {
    events[event_count++] = 1;
    return before_failure ? data_frame_make(cmd, STATUS_DEVICE_MODE_ERROR, 0, NULL) : NULL;
}
static data_frame_tx_t *after_hf_reader_run(uint16_t cmd, uint16_t status, uint16_t length, uint8_t *data) {
    events[event_count++] = 3;
    return after_failure ? data_frame_make(cmd, STATUS_HF_ERR_CRC, 0, NULL) : NULL;
}
static uint8_t sent[NETDATA_MAX_DATA_LENGTH + 10];
static uint16_t sent_length;
static void auto_response_data(data_frame_tx_t *response) {
    sends++; sent_length = response->length; memcpy(sent, response->buffer, sent_length);
}
'''

CASES = r'''
static cmd_processor originals[ARRAY_SIZE(m_data_cmd_map)];
static data_frame_tx_t *spy(uint16_t cmd, uint16_t status, uint16_t length, uint8_t *data) {
    calls++; events[event_count++] = 2;
    if (fault == 1) return NULL;
    static data_frame_tx_t null_buffer = { .buffer = NULL, .length = 10 };
    if (fault == 2) return &null_buffer;
    for (unsigned i = 0; i < (unsigned)ARRAY_SIZE(m_data_cmd_map); i++) {
        if (m_data_cmd_map[i].cmd != cmd) continue;
        data_frame_tx_t *result = originals[i](cmd, status, length, data);
        if (fault == 3) result->length = 9;
        if (fault == 4) m_netdata_frame_tx_buf.pre.len = U16HTONS(4096);
        if (fault == 5) m_netdata_frame_tx_buf.pre.cmd = U16HTONS(999);
        if (fault == 6) m_netdata_frame_tx_buf.pre.sof = 0;
        if (fault == 7) {
            uint8_t oversized[17] = {0};
            return data_frame_make(cmd, STATUS_HF_TAG_OK, 17, oversized);
        }
        return result;
    }
    assert(0); return NULL;
}
static uint8_t request[4097];
static unsigned used;
static void reset(void) {
    memset(request, 0, sizeof(request)); request[0] = 1; used = 2;
    auth_calls = read_calls = sends = calls = event_count = 0;
    before_failure = after_failure = fault = 0; failure_block = 255;
}
static void add(uint16_t cmd, uint16_t length, uint8_t block) {
    assert(used + 4 + length <= sizeof(request));
    request[1]++; request[used++] = cmd >> 8; request[used++] = cmd;
    request[used++] = length >> 8; request[used++] = length;
    memset(request + used, 0, length);
    if (length >= 2) { request[used] = 0x60; request[used + 1] = block; }
    used += length;
}
static const uint8_t *run(uint16_t outer_status) {
    on_data_frame_received(DATA_CMD_EXECUTE_BATCH, 0, used, request);
    assert(sends == 1);
    const netdata_frame_preamble_t *pre = (const void *)sent;
    assert(U16NTOHS(pre->cmd) == DATA_CMD_EXECUTE_BATCH);
    assert(U16NTOHS(pre->status) == outer_status);
    if (outer_status == STATUS_PAR_ERR) {
        assert(U16NTOHS(pre->len) == 0); assert(calls == 0); assert(event_count == 0);
        assert(auth_calls == 0 && read_calls == 0);
    }
    return sent + sizeof(*pre);
}
static const uint8_t *record(const uint8_t *p, uint16_t cmd, uint16_t status, uint16_t length) {
    assert(batch_read_u16(p) == cmd); assert(batch_read_u16(p + 2) == status);
    assert(batch_read_u16(p + 4) == length); return p + 6;
}
int main(void) {
    for (unsigned i = 0; i < (unsigned)ARRAY_SIZE(m_data_cmd_map); i++) {
        originals[i] = m_data_cmd_map[i].cmd_processor;
        if (m_data_cmd_map[i].cmd != DATA_CMD_EXECUTE_BATCH) m_data_cmd_map[i].cmd_processor = spy;
    }
    reset(); add(DATA_CMD_MF1_READ_ONE_BLOCK, 8, 2); add(DATA_CMD_GET_ACTIVE_SLOT, 0, 0);
    const uint8_t *p = run(STATUS_SUCCESS);
    assert(p[0] == 1 && p[1] == 2 && p[2] == 2 && p[3] == 0);
    p = record(p + 4, DATA_CMD_MF1_READ_ONE_BLOCK, STATUS_HF_TAG_OK, 16);
    for (unsigned i = 0; i < 16; i++) assert(p[i] == 2);
    p = record(p + 16, DATA_CMD_GET_ACTIVE_SLOT, STATUS_SUCCESS, 1); assert(p[0] == 3);
    assert(calls == 2 && auth_calls == 1 && read_calls == 1);
    assert(event_count == 4 && events[0] == 1 && events[1] == 2 && events[2] == 3 && events[3] == 2);

    /* Every ordinary GET, both provided key types, and the 32-entry boundary. */
    reset();
    uint16_t gets[] = {1000, 1002, 1017, 1018, 1033};
    for (unsigned i = 0; i < 5; i++) add(gets[i], 0, 0);
    add(2008, 8, 1); request[used - 8] = 0x61;
    p = run(STATUS_SUCCESS); assert(p[2] == 6 && p[3] == 0);
    reset(); for (unsigned i = 0; i < 32; i++) add(2008, 8, i);
    p = run(STATUS_SUCCESS); assert(p[2] == 32 && p[3] == 0 && auth_calls == 32);
    assert(batch_read_u16(sent + 6) == 4 + 32 * 22);

    /* Ordinary failures retain their status and stop after the executed prefix. */
    reset(); add(1000, 0, 0); add(2008, 8, 7); add(1018, 0, 0); failure_block = 7;
    p = run(STATUS_SUCCESS); assert(p[1] == 3 && p[2] == 2 && p[3] == 1 && calls == 2);
    p = record(p + 4, 1000, STATUS_SUCCESS, 2); assert(p[0] == 2 && p[1] == 2);
    record(p + 2, 2008, STATUS_MF_ERR_AUTH, 0); assert(read_calls == 0);
    reset(); add(2008, 8, 0); before_failure = 1;
    p = run(STATUS_SUCCESS); assert(p[2] == 1 && p[3] == 1 && calls == 0 && event_count == 1);
    record(p + 4, 2008, STATUS_DEVICE_MODE_ERROR, 0);
    reset(); add(2008, 8, 0); after_failure = 1;
    p = run(STATUS_SUCCESS); assert(p[3] == 1 && event_count == 3);
    record(p + 4, 2008, STATUS_HF_ERR_CRC, 0);

    for (unsigned f = 1; f <= 7; f++) {
        reset(); add(2008, 8, 0); add(1018, 0, 0); fault = f;
        p = run(STATUS_SUCCESS); assert(p[2] == 1 && p[3] == 2 && calls == 1);
        record(p + 4, 2008, STATUS_PAR_ERR, 0);
    }
    /* Bad final entries must not execute even an earlier valid read. */
    uint16_t forbidden[] = {0, 1001, 1003, 1010, 1013, 1014, 1035, 1990, 2000, 2009, 2012, 2015, 4008, 65535};
    for (unsigned i = 0; i < sizeof(forbidden) / sizeof(forbidden[0]); i++) {
        reset(); add(2008, 8, 0); add(forbidden[i], 0, 0); run(STATUS_PAR_ERR);
    }
    reset(); run(STATUS_PAR_ERR);
    reset(); add(1000, 0, 0); request[0] = 2; run(STATUS_PAR_ERR);
    reset(); add(1000, 0, 0); request[1] = 33; run(STATUS_PAR_ERR);
    reset(); add(1000, 0, 0); request[1] = 2; run(STATUS_PAR_ERR);
    reset(); add(1000, 1, 0); run(STATUS_PAR_ERR);
    reset(); add(2008, 7, 0); run(STATUS_PAR_ERR);
    reset(); add(2008, 8, 0); request[6] = 0x62; run(STATUS_PAR_ERR);
    reset(); add(2008, 8, 0); used--; run(STATUS_PAR_ERR);
    reset(); add(1000, 0, 0); used++; run(STATUS_PAR_ERR);
    reset(); request[1] = 1; used = 3; run(STATUS_PAR_ERR);
    reset(); request[1] = 1; used = 4097; run(STATUS_PAR_ERR);
    reset(); add(1000, 0, 0); request[4] = request[5] = 255; run(STATUS_PAR_ERR);
    reset(); used = 1; run(STATUS_PAR_ERR);
    reset(); on_data_frame_received(1990, 0, 2, NULL); assert(sends == 1 && calls == 0);

    /* Oversized build-time version strings must fail budget preflight. */
    reset(); for (unsigned i = 0; i < 32; i++) add(1017, 0, 0);
    if (4 + 32 * (6 + strlen(GIT_VERSION)) > 4096) run(STATUS_PAR_ERR);
    else { p = run(STATUS_SUCCESS); assert(p[2] == 32 && p[3] == 0); }

    /* Legacy calls still send once, keep hooks/override order, and preserve NULL. */
    reset(); uint8_t read_payload[8] = {0x60};
    on_data_frame_received(2008, 0, 8, read_payload);
    assert(sends == 1 && calls == 1 && event_count == 3 && events[0] == 1 && events[1] == 2 && events[2] == 3);
    reset(); before_failure = 1; on_data_frame_received(2008, 0, 8, read_payload);
    assert(sends == 1 && calls == 0 && event_count == 1);
    reset(); after_failure = 1; on_data_frame_received(2008, 0, 8, read_payload);
    assert(sends == 1 && batch_read_u16(sent + 4) == STATUS_HF_ERR_CRC);
    reset(); fault = 1; on_data_frame_received(1000, 0, 0, NULL); assert(sends == 0 && calls == 1);
    reset(); on_data_frame_received(65535, 0, 0, NULL);
    assert(sends == 1 && calls == 0 && batch_read_u16(sent + 4) == STATUS_INVALID_CMD && sent_length == 10);
    return 0;
}
'''


def main():
    app = (SRC / "app_cmd.c").read_text()
    framing = (SRC / "utils/dataframe.c").read_text()
    names = ["get_app_version", "get_device_mode", "get_git_version", "get_active_slot",
             "get_device_model", "mf1_read_one_block"]
    handlers = "".join(function(app, "cmd_processor_" + name) for name in names)
    start = app.index("static data_frame_tx_t *execute_command(")
    batch = app[start:app.index("static cmd_data_map_t m_data_cmd_map[]", start)]
    # Use the actual production rows, with hardware-only read hooks replaced by traced stubs.
    rows = app[app.index("static cmd_data_map_t m_data_cmd_map[]"):]
    rows = rows[:rows.index("\n};")]
    allowed = ["DATA_CMD_GET_APP_VERSION", "DATA_CMD_GET_DEVICE_MODE", "DATA_CMD_GET_GIT_VERSION",
               "DATA_CMD_GET_ACTIVE_SLOT", "DATA_CMD_GET_DEVICE_MODEL", "DATA_CMD_MF1_READ_ONE_BLOCK",
               "DATA_CMD_EXECUTE_BATCH"]
    selected = [line for line in rows.splitlines() if any("{    " + name + "," in line for name in allowed)]
    assert len(selected) == 7
    table = "static cmd_data_map_t m_data_cmd_map[] = {\n" + "\n".join(selected) + "\n};\n"
    # Skip the forward declaration when extracting the real dispatcher definition.
    tail = app[app.index("/**@brief Function to process data frame(cmd)"):]
    code = (MOCKS + function(framing, "compute_lrc") + function(framing, "data_frame_make") +
            HOOKS + handlers + batch + table + function(tail, "execute_command") +
            function(tail, "on_data_frame_received") + CASES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "batch.c"
        source.write_text(code)
        for version in ("test-git", "v" * 128):
            binary = root / "batch-test"
            subprocess.run([
                os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                "-Wno-unused-parameter", "-Wno-sign-compare", "-DPROJECT_CHAMELEON_ULTRA",
                '-DGIT_VERSION="' + version + '"', "-I", str(SRC), "-I", str(SRC / "utils"),
                "-I", str(FW / "common"), str(source), "-o", str(binary),
            ], check=True)
            subprocess.run([str(binary)], check=True)
    print("Batch RPC: actual C preflight, bounds, prefix stops, hooks, TX reuse and legacy dispatch passed")


if __name__ == "__main__":
    main()
