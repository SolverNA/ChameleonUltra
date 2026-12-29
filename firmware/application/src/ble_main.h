#ifndef BLE_MAIN_H
#define BLE_MAIN_H

#include "ble_bas.h"
#include "ble_gatts.h"
#include "ble_nus.h"
#include "nrfx_saadc.h"

extern uint16_t batt_lvl_in_milli_volts;
extern uint8_t percentage_batt_lvl;

// GET_LINK_INFO v1: twelve big-endian uint32 words in this order on the wire.
typedef struct {
    uint32_t schema;
    uint32_t connected;
    uint32_t ci_units_1_25ms;
    uint32_t slave_latency;
    uint32_t supervision_units_10ms;
    uint32_t att_mtu;
    uint32_t tx_data_octets;
    uint32_t rx_data_octets;
    uint32_t tx_phy;
    uint32_t rx_phy;
    uint32_t notification_success_count;
    uint32_t notification_resources_count;
} ble_link_info_t;

void ble_get_link_info(ble_link_info_t *info);

typedef void (*lf_adc_callback_t)(nrf_saadc_value_t *, size_t);

void ble_slave_init(void);
void advertising_start(bool erase_bonds);
void advertising_stop(void);
void delete_bonds_all(void);
void nus_data_response(uint8_t *p_data, uint16_t length);
bool is_nus_working(void);
void set_ble_connect_key(uint8_t *key);

void register_lf_adc_callback(lf_adc_callback_t cb);
void unregister_lf_adc_callback(void);

#endif
