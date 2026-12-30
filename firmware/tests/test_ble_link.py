"""Compile actual link diagnostics, wire handler and NUS sender against SDK BLE types."""
import os
from pathlib import Path
import subprocess
import tempfile

FW = Path(__file__).resolve().parents[1]
SRC = FW / "application/src"
SDK = FW / "nrf52_sdk"


def function(source, name):
    start = source.rfind("\n", 0, source.index(name + "(")) + 1
    opening = source.index("{", start)
    end, depth = opening + 1, 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end] + "\n"


MOCKS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#define SVCALL_AS_NORMAL_FUNCTION
#include "ble.h"
#include "ble_hci.h"
#include "app_status.h"
#include "data_cmd.h"
#include "dataframe.h"
#include "netdata.h"
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define NRF_LOG_INFO(...) ((void)0)
#define NRF_LOG_DEBUG(...) ((void)0)
#define NRF_LOG_ERROR(...) ((void)0)
#define NRF_LOG_HEXDUMP_DEBUG(...) ((void)0)
#define APP_ERROR_CHECK(code) assert((code) == NRF_SUCCESS)
static unsigned critical, critical_entries;
#define CRITICAL_REGION_ENTER() { assert(!critical); critical = 1; critical_entries++;
#define CRITICAL_REGION_EXIT() assert(critical); critical = 0; }
typedef uint32_t ret_code_t;
typedef struct { unsigned unused; } nrf_ble_gatt_t;
static unsigned stack_step;
#define APP_BLE_CONN_CFG_TAG 1
#define NRF_SDH_BLE_OBSERVER(...) ((void)0)
static ret_code_t nrf_sdh_enable_request(void) { assert(stack_step++ == 0); return NRF_SUCCESS; }
static ret_code_t nrf_sdh_ble_default_cfg_set(uint8_t tag, uint32_t *ram) {
    assert(stack_step++ == 1 && tag == 1); *ram = 0x20002ee8; return NRF_SUCCESS;
}
uint32_t sd_ble_cfg_set(uint32_t id, const ble_cfg_t *cfg, uint32_t ram) {
    assert(stack_step++ == 2 && id == BLE_CONN_CFG_GATTS && ram == 0x20002ee8);
    assert(cfg->conn_cfg.conn_cfg_tag == 1 && cfg->conn_cfg.params.gatts_conn_cfg.hvn_tx_queue_size == 4);
    return NRF_SUCCESS;
}
static ret_code_t nrf_sdh_ble_enable(uint32_t *ram) {
    assert(stack_step++ == 3 && *ram == 0x20002ee8); return NRF_SUCCESS;
}
static unsigned m_nus;
static uint16_t m_conn_handle = 7, m_ble_nus_max_data_len = 20;
static bool g_is_ble_connected = true;
#define OPCODE_LENGTH 1
#define HANDLE_LENGTH 2
static netdata_frame_raw_t m_netdata_frame_tx_buf;
static data_frame_tx_t m_frame_tx_buf_info = { .buffer = (uint8_t *)&m_netdata_frame_tx_buf };
static uint32_t send_results[8];
static unsigned send_steps, send_step, offsets[8], lengths[8], disconnect_at;
static uint8_t bytes[64];
static ret_code_t ble_nus_data_send(unsigned *nus, uint8_t *data, uint16_t *length, uint16_t handle) {
    assert(nus == &m_nus && handle == 7 && send_step < send_steps);
    offsets[send_step] = data - bytes; lengths[send_step] = *length;
    uint32_t result = send_results[send_step++];
    if (send_step == disconnect_at) g_is_ble_connected = false;
    return result;
}
'''

CASES = r'''
static ble_link_info_t snapshot(void) {
    ble_link_info_t out; ble_get_link_info(&out); assert(!critical); return out;
}
static void check_wire(ble_link_info_t *info) {
    unsigned entries = critical_entries;
    data_frame_tx_t *reply = cmd_processor_get_link_info(1991, 0, 0, NULL);
    assert(critical_entries == entries + 1 && reply->length == 58);
    assert(U16NTOHS(m_netdata_frame_tx_buf.pre.cmd) == 1991);
    assert(U16NTOHS(m_netdata_frame_tx_buf.pre.status) == STATUS_SUCCESS);
    assert(U16NTOHS(m_netdata_frame_tx_buf.pre.len) == 48);
    uint32_t words[12]; memcpy(words, info, sizeof(words));
    for (unsigned i = 0; i < 12; i++) {
        uint8_t *p = m_netdata_frame_tx_buf.data + 4 * i;
        uint32_t word = ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
        assert(word == words[i]);
    }
    uint8_t invalid = 1;
    entries = critical_entries;
    cmd_processor_get_link_info(1991, 0, 1, &invalid);
    assert(critical_entries == entries && U16NTOHS(m_netdata_frame_tx_buf.pre.status) == STATUS_PAR_ERR);
    assert(U16NTOHS(m_netdata_frame_tx_buf.pre.len) == 0);
}
int main(void) {
    assert(DATA_CMD_GET_LINK_INFO == 1991 && sizeof(ble_link_info_t) == 48);
    ble_stack_init(); assert(stack_step == 4);
    ble_link_info_t info = snapshot();
    assert(info.schema == 1 && !info.connected && info.att_mtu == 23 && !info.tx_phy && !info.tx_data_octets);
    check_wire(&info);
    ble_evt_t event = {0};
    event.header.evt_id = BLE_GAP_EVT_CONNECTED;
    event.evt.gap_evt.params.connected.conn_params = (ble_gap_conn_params_t){12, 24, 0, 400};
    link_info_on_gap_event(&event);
    info = snapshot();
    assert(info.connected == 1 && info.ci_units_1_25ms == 24 && info.supervision_units_10ms == 400);
    event.header.evt_id = BLE_GAP_EVT_CONN_PARAM_UPDATE;
    event.evt.gap_evt.params.conn_param_update.conn_params = (ble_gap_conn_params_t){12, 12, 2, 500};
    link_info_on_gap_event(&event);
    nrf_ble_gatt_evt_t gatt = { .evt_id = NRF_BLE_GATT_EVT_ATT_MTU_UPDATED, .conn_handle = 99 };
    gatt.params.att_mtu_effective = 247;
    gatt_evt_handler(NULL, &gatt); assert(snapshot().att_mtu == 23);
    gatt.conn_handle = 7; gatt_evt_handler(NULL, &gatt); assert(snapshot().att_mtu == 247);
    event.header.evt_id = BLE_GAP_EVT_DATA_LENGTH_UPDATE;
    event.evt.gap_evt.params.data_length_update.effective_params.max_tx_octets = 251;
    event.evt.gap_evt.params.data_length_update.effective_params.max_rx_octets = 200;
    link_info_on_gap_event(&event);
    event.header.evt_id = BLE_GAP_EVT_PHY_UPDATE;
    event.evt.gap_evt.params.phy_update = (ble_gap_evt_phy_update_t){0, BLE_GAP_PHY_2MBPS, BLE_GAP_PHY_1MBPS};
    link_info_on_gap_event(&event);
    event.evt.gap_evt.params.phy_update = (ble_gap_evt_phy_update_t){1, 0, 0};
    link_info_on_gap_event(&event);
    info = snapshot();
    assert(info.ci_units_1_25ms == 12 && info.slave_latency == 2 && info.supervision_units_10ms == 500);
    assert(info.tx_data_octets == 251 && info.rx_data_octets == 200 && info.tx_phy == 2 && info.rx_phy == 1);
    m_ble_nus_max_data_len = 20;
    send_results[0] = NRF_SUCCESS; send_results[1] = NRF_ERROR_RESOURCES;
    send_results[2] = NRF_SUCCESS; send_results[3] = NRF_SUCCESS; send_steps = 4;
    nus_data_response(bytes, 50);
    assert(send_step == 4 && offsets[0] == 0 && offsets[1] == 20 && offsets[2] == 20 && offsets[3] == 40);
    assert(lengths[0] == 20 && lengths[1] == 20 && lengths[2] == 20 && lengths[3] == 10);
    info = snapshot(); assert(info.notification_success_count == 3 && info.notification_resources_count == 1);
    /* Busy/resources retain the current fragment; terminal errors must not retry. */
    send_step = 0; send_steps = 2;
    send_results[0] = NRF_ERROR_BUSY; send_results[1] = NRF_SUCCESS;
    nus_data_response(bytes, 10);
    assert(send_step == 2 && offsets[0] == 0 && offsets[1] == 0);
    uint32_t terminal[] = {NRF_ERROR_INVALID_STATE, NRF_ERROR_NOT_FOUND};
    for (unsigned i = 0; i < ARRAYLEN(terminal); i++) {
        send_step = 0; send_steps = 1; send_results[0] = terminal[i];
        nus_data_response(bytes, 50); assert(send_step == 1 && g_is_ble_connected);
        send_step = 0; send_steps = 2;
        send_results[0] = NRF_SUCCESS; send_results[1] = terminal[i];
        nus_data_response(bytes, 50); assert(send_step == 2 && offsets[1] == 20);
    }
    send_step = 0; send_steps = 1; disconnect_at = 1; send_results[0] = NRF_ERROR_RESOURCES;
    nus_data_response(bytes, 50); assert(send_step == 1 && !g_is_ble_connected);
    disconnect_at = 0;
    m_link_info.notification_resources_count = 0x01020304;
    info = snapshot(); check_wire(&info);
    ble_link_info_t again = snapshot(); assert(memcmp(&again, &info, sizeof(info)) == 0);
    event.header.evt_id = BLE_GAP_EVT_DISCONNECTED; link_info_on_gap_event(&event);
    info = snapshot(); assert(!info.connected && !info.ci_units_1_25ms && info.att_mtu == 23);
    assert(!info.tx_phy && !info.rx_phy && !info.tx_data_octets && !info.notification_success_count && !info.notification_resources_count);
    check_wire(&info);
    event.header.evt_id = BLE_GAP_EVT_CONNECTED; link_info_on_gap_event(&event);
    info = snapshot(); assert(info.connected && !info.notification_success_count);
    /* A new peer must not inherit the previous connection's negotiated MTU. */
    m_ble_nus_max_data_len = 244;
    link_info_on_gap_event(&event);
    assert(m_ble_nus_max_data_len == 20 && snapshot().att_mtu == 23);
    gatt_evt_handler(NULL, &gatt);
    assert(m_ble_nus_max_data_len == 244 && snapshot().att_mtu == 247);
    event.header.evt_id = BLE_GAP_EVT_DISCONNECTED; link_info_on_gap_event(&event);
    assert(m_ble_nus_max_data_len == 20 && snapshot().att_mtu == 23);
    return 0;
}
'''


def main():
    ble = (SRC / "ble_main.c").read_text()
    header = (SRC / "ble_main.h").read_text()
    gatt = (SDK / "components/ble/nrf_ble_gatt/nrf_ble_gatt.h").read_text()
    framing = (SRC / "utils/dataframe.c").read_text()
    app = (SRC / "app_cmd.c").read_text()
    info_type = header[header.index("// GET_LINK_INFO"):header.index("void ble_get_link_info")]
    gatt_type = gatt[gatt.index("typedef enum"):gatt.index("// Forward declaration")]
    state = ble[ble.index("static volatile ble_link_info_t"):ble.index("// Simple function to provide")]
    rows = app[app.index("static cmd_data_map_t m_data_cmd_map[]"):]
    assert "{    DATA_CMD_GET_LINK_INFO," in rows
    assert "link_info_on_gap_event(p_ble_evt);" in function(ble, "ble_evt_handler")
    code = (MOCKS + info_type + gatt_type + state + function(ble, "ble_stack_init") +
            function(ble, "gatt_evt_handler") + function(ble, "nus_data_response") +
            function(framing, "compute_lrc") + function(framing, "data_frame_make") +
            function(app, "cmd_processor_get_link_info") + CASES)
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "ble.c"
        # SDK BLE types need only this CMSIS qualifier, not host-incompatible MMIO headers.
        (Path(directory) / "nrf.h").write_text("#define __STATIC_INLINE static inline\n")
        source.write_text(code)
        binary = Path(directory) / "ble-test"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
            "-Wno-unused-parameter", "-I", directory, "-I", str(SRC), "-I", str(SRC / "utils"),
            "-I", str(FW / "common"), "-I", str(SDK / "components/softdevice/s140/headers"),
            str(source), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
    print("BLE link: SDK events, atomic snapshot, wire, queue and bounded NUS terminal errors passed")


if __name__ == "__main__":
    main()
