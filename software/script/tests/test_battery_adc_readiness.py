#!/usr/bin/env python3
"""Compile actual firmware battery functions with ADC/LED mocks; no device access."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

SRC = Path(__file__).resolve().parents[3] / "firmware/application/src"


def function(source, name):
    match = re.search(r"^[A-Za-z_][^;\n]*\b" + re.escape(name) + r"\([^;]*?\)\s*\{", source, re.M)
    if match is None:
        raise ValueError(f"Function not found: {name}")
    opening = source.index("{", match.start())
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end] + "\n"


def define(source, name):
    lines = source.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(r"#define\s+" + name + r"\b", line))
    end = start
    while lines[end].endswith("\\"):
        end += 1
    return "\n".join(lines[start:end + 1]) + "\n"


MOCKS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <setjmp.h>
#include "battery_health.h"
#define APP_TIMER_TICKS(ms) (ms)
#define UNUSED_PARAMETER(x) ((void)(x))
#define NRF_SUCCESS 0
#define NRF_ERROR_INVALID_STATE 1
#define NRF_ERROR_RESOURCES 2
#define NRF_ERROR_BUSY 3
#define NRF_ERROR_FORBIDDEN 4
#define BLE_ERROR_GATTS_SYS_ATTR_MISSING 5
#define BLE_CONN_HANDLE_ALL 0xFFFF
#define NRF_LOG_INFO(...) ((void)0)
#define APP_ERROR_CHECK(x) do { if ((x) != NRF_SUCCESS) longjmp(adc_error, 1); } while (0)
#define APP_ERROR_HANDLER(x) assert(!(x))
#define RGB_LIST_NUM 8
#define RGB_RED 0
#define RGB_YELLOW 1
#define RGB_GREEN 2
#define RGB_CYAN 3
typedef uint32_t ret_code_t;
typedef int16_t nrf_saadc_value_t;
static jmp_buf adc_error;
static void *m_lf_adc_callback;
static int m_bas, m_battery_recheck_timer_id;
static bool g_is_low_battery_shutdown, sample_during_wait;
static uint32_t adc_status, sample_calls, notifications, rechecks, shutdowns, last_recheck;
static nrf_saadc_value_t adc_value;
static uint32_t delays[20], delay_count, now, color, led_mask;
static uint32_t pins[8] = {0, 1, 2, 3, 4, 5, 6, 7};
bool battery_level_is_ready(void);
static void battery_level_meas_timeout_handler(void *context);
/* FIRMWARE_CONSTANTS */
static ret_code_t nrfx_saadc_sample_convert(unsigned channel, nrf_saadc_value_t *out) {
    assert(channel == ADC_CHANNEL); sample_calls++;
    if (adc_status == NRF_SUCCESS) *out = adc_value;
    return adc_status;
}
static ret_code_t ble_bas_battery_level_update(void *bas, uint8_t percent, unsigned handle) {
    assert(bas == &m_bas && handle == BLE_CONN_HANDLE_ALL);
    assert(battery_level_is_ready());
    (void)percent; notifications++; return NRF_SUCCESS;
}
static ret_code_t app_timer_start(int timer, uint32_t delay, void *context) {
    assert(timer == m_battery_recheck_timer_id && context == NULL);
    rechecks++; last_recheck = delay; return NRF_SUCCESS;
}
static void sleep_timer_start(uint32_t delay) { assert(delay == SLEEP_NO_BATTERY_SHUTDOWN); shutdowns++; }
static uint32_t *hw_get_led_array(void) { return pins; }
static void nrf_gpio_pin_set(uint32_t pin) { assert(pin < 8); led_mask |= 1U << pin; }
static void nrf_gpio_pin_clear(uint32_t pin) { assert(pin < 8); led_mask &= ~(1U << pin); }
static void set_slot_light_color(uint8_t value) { color = value; }
static void rgb_marquee_stop(void) {}
static uint32_t app_timer_cnt_get(void) { return now; }
static void bsp_delay_ms(uint32_t ms) {
    /* Old percentage==0 waiting fails this bound rather than hanging the test. */
    assert(delay_count < sizeof(delays) / sizeof(delays[0]));
    delays[delay_count++] = ms; now += ms;
    if (sample_during_wait && ms == 100) {
        assert(!battery_level_is_ready());
        sample_during_wait = false;
        battery_level_meas_timeout_handler(NULL);
    }
}
'''

CASES = r'''
int main(void) {
    assert(!battery_level_is_ready() && percentage_batt_lvl == 0);
    m_lf_adc_callback = &m_bas;
    battery_level_meas_timeout_handler(NULL);
    assert(!battery_level_is_ready() && sample_calls == 0 && m_low_battery_count == 0);
    m_lf_adc_callback = NULL;
    adc_status = NRF_ERROR_BUSY;
    if (setjmp(adc_error) == 0) {
        battery_level_meas_timeout_handler(NULL);
        assert(0); /* Existing APP_ERROR_CHECK must reject an unsuccessful conversion. */
    }
    assert(!battery_level_is_ready() && notifications == 0 && m_low_battery_count == 0);
    adc_status = NRF_SUCCESS; adc_value = 0;
    sample_during_wait = true;
    show_battery(); /* A completed 0% sample ends the initial wait. */
    assert(battery_level_is_ready() && percentage_batt_lvl == 0 && sample_calls == 2);
    assert(delay_count == 6 && delays[0] == 100 && delays[1] == 100);
    assert(delays[2] == 180 && delays[3] == 140 && delays[4] == 180 && delays[5] == 140);
    assert(m_battery_status_display_active && m_battery_status_display_leds == 0);
    assert(color == RGB_RED && led_mask == 0 && m_battery_status_display_started_at == now);
    assert(m_low_battery_count == 1 && rechecks == 1 && last_recheck == APP_TIMER_TICKS(1000));
    assert(!g_is_low_battery_shutdown && shutdowns == 0);
    m_lf_adc_callback = &m_bas;
    battery_level_meas_timeout_handler(NULL);
    assert(battery_level_is_ready() && percentage_batt_lvl == 0 && sample_calls == 2);
    assert(m_low_battery_count == 1 && rechecks == 1 && shutdowns == 0);
    m_lf_adc_callback = NULL;
    delay_count = 0;
    show_battery(); /* Already-ready zero must skip the initial 100/100 ms loop. */
    assert(sample_calls == 2 && delay_count == 4 && delays[0] == 180 && delays[1] == 140);
    battery_level_meas_timeout_handler(NULL);
    assert(m_low_battery_count == 2 && g_is_low_battery_shutdown && shutdowns == 1 && rechecks == 1);
    adc_value = 9300; /* The actual voltage conversion/curve yields a nonzero sample. */
    battery_level_meas_timeout_handler(NULL);
    assert(battery_level_is_ready() && percentage_batt_lvl > 0);
    assert(m_low_battery_count == 0 && !g_is_low_battery_shutdown && shutdowns == 1);
    adc_value = 0;
    battery_level_meas_timeout_handler(NULL);
    assert(m_low_battery_count == 1 && rechecks == 2 && !g_is_low_battery_shutdown && shutdowns == 1);
    battery_level_meas_timeout_handler(NULL);
    assert(m_low_battery_count == 2 && g_is_low_battery_shutdown && shutdowns == 2 && rechecks == 2);
    return 0;
}
'''


def test_battery_adc_readiness():
    ble = (SRC / "ble_main.c").read_text()
    app = (SRC / "app_main.c").read_text()
    sleep = (SRC / "utils/syssleep.h").read_text()
    names = ("ADC_CHANNEL", "ADC_REF_VOLTAGE_IN_MILLIVOLTS", "ADC_RES_12BIT",
             "ADC_PRE_SCALING_COMPENSATION", "ADC_RESULT_IN_MILLI_VOLTS",
             "LOW_BATT_SHUTDOWN_COUNT", "BATTERY_LEVEL_RECHECK_DELAY",
             "BATTERY_FULL_CHARGE_REFERENCE_MV", "BATTERY_CURVE_BASE_FULL_MV", "BATTERY_CURVE_SCALE")
    constants = "".join(define(ble, name) for name in names) + define(sleep, "SLEEP_NO_BATTERY_SHUTDOWN")
    globals_ = "".join(re.search(r"^.*\b" + name + r"\s*=.*;$", source, re.M)[0] + "\n"
                       for source, name in [(ble, "batt_lvl_in_milli_volts"), (ble, "percentage_batt_lvl"),
                                            (ble, "m_battery_level_ready"), (ble, "m_low_battery_count"),
                                            (app, "m_battery_status_display_active"),
                                            (app, "m_battery_status_display_started_at"),
                                            (app, "m_battery_status_display_leds")])
    code = (MOCKS.replace("/* FIRMWARE_CONSTANTS */", constants) + globals_ +
            function(ble, "map_clamped") + function(ble, "BATVOL2PERCENT") +
            function(ble, "battery_level_is_ready") + function(ble, "battery_level_meas_timeout_handler") +
            function(app, "show_battery") + CASES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source, binary = root / "battery-adc.c", root / "battery-adc-test"
        source.write_text(code)
        for platform in ("PROJECT_CHAMELEON_ULTRA", "PROJECT_CHAMELEON_LITE"):
            subprocess.run([os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-D" + platform, "-I", str(SRC / "utils"), str(source),
                            str(SRC / "utils/battery_health.c"), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    test_battery_adc_readiness()
    print("Battery ADC: actual C pending/failed/zero readiness, LF skip, display exit and two-sample shutdown passed (Ultra/Lite)")
