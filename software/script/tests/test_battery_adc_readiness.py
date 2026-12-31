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
static bool g_is_low_battery_shutdown, m_is_field_on, g_usb_led_marquee_enable;
static bool m_is_a_btn_release, m_is_b_btn_release, m_is_a_btn_press, m_is_b_btn_press, m_is_btn_long_press;
static bool off_requested, critical_during_delay, queued_critical, critical_on_gpio, show_on_button;
static unsigned system_on_calls, system_off_calls, idle_restarts, button_actions, critical_depth;
enum { IRQ_NONE, IRQ_BEFORE_ENTER, IRQ_DURING_REARM, IRQ_AFTER_EXIT };
static unsigned inject_critical;
static void critical_enter(void);
static void critical_exit(void);
#define CRITICAL_REGION_ENTER() critical_enter()
#define CRITICAL_REGION_EXIT() critical_exit()
static uint32_t adc_status, sample_calls, notifications, rechecks, shutdowns, last_recheck;
static nrf_saadc_value_t adc_value;
static uint32_t delays[128], delay_count, now, color, led_mask;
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
static void sleep_timer_start(uint32_t delay) {
    if (delay == SLEEP_NO_BATTERY_SHUTDOWN) { shutdowns++; off_requested = true; }
    else {
        assert(delay == SLEEP_DELAY_MS_BUTTON_CLICK); idle_restarts++; off_requested = false;
        if (inject_critical == IRQ_DURING_REARM) { assert(critical_depth); queued_critical = true; }
    }
}
static void deliver_critical_irq(void) {
    assert(!critical_depth); adc_value = 0;
    battery_level_meas_timeout_handler(NULL);
}
static void critical_enter(void) {
    assert(!critical_depth);
    if (inject_critical == IRQ_BEFORE_ENTER) deliver_critical_irq();
    critical_depth++;
}
static void critical_exit(void) {
    assert(critical_depth == 1); critical_depth--;
    if (queued_critical || inject_critical == IRQ_AFTER_EXIT) {
        queued_critical = false; deliver_critical_irq();
    }
}
static void nrf_pwr_mgmt_run(void) { system_on_calls++; }
static void system_off_enter(void) { system_off_calls++; }
static void sleep_system_run(void (*off)(void), void (*on)(void)) {
    if (off_requested) { off_requested = false; off(); } else on();
}
static unsigned settings_get_button_press_config(char button) { (void)button; return 0; }
static unsigned settings_get_long_button_press_config(char button) { (void)button; return 0; }
static void show_battery(void);
static void run_button_function_by_settings(unsigned fn) { (void)fn; button_actions++; if (show_on_button) show_battery(); }
static uint8_t tag_emulation_get_slot(void) { return 3; }
static uint8_t get_color_by_slot(uint8_t slot) { assert(slot == 3); return RGB_GREEN; }
static uint32_t *hw_get_led_array(void) { return pins; }
static void nrf_gpio_pin_set(uint32_t pin) {
    assert(pin < 8);
    if (critical_on_gpio) { critical_on_gpio = false; now = (now + 7) & 0xFFFFFFU; deliver_critical_irq(); }
    led_mask |= 1U << pin;
}
static void nrf_gpio_pin_clear(uint32_t pin) { assert(pin < 8); led_mask &= ~(1U << pin); }
static void set_slot_light_color(uint8_t value) { color = value; }
static void rgb_marquee_stop(void) { assert(!critical_depth); }
static uint32_t app_timer_cnt_get(void) { return now; }
static void bsp_delay_ms(uint32_t ms) {
    assert(!critical_depth); /* No animation/PWM wait may occur inside the timer guard. */
    assert(delay_count < sizeof(delays) / sizeof(delays[0]));
    delays[delay_count++] = ms; now = (now + ms) & 0xFFFFFFU;
    if (critical_during_delay) { critical_during_delay = false; deliver_critical_irq(); }
}
static uint32_t app_timer_cnt_diff_compute(uint32_t a, uint32_t b) { return (a - b) & 0xFFFFFFU; }
static void play_power_on_animation(uint8_t slot, uint8_t direction, uint8_t slot_color) {
    (void)direction; color = slot_color; led_mask = 1U << slot;
}
static bool battery_status_display_cancel_on_button(void);
static void battery_status_display_on_button_cancel(void);
'''

CASES = r'''
static void advance(unsigned ms) {
    now = (now + ms) & 0xFFFFFFU;
    battery_status_display_process();
}
static void reset_display(void) {
    m_battery_level_ready = false; m_battery_status_display_active = false;
    m_battery_status_display_phase = BATTERY_DISPLAY_IDLE; m_low_battery_count = 0;
    g_is_low_battery_shutdown = false; off_requested = false; delay_count = 0;
    inject_critical = IRQ_NONE; critical_during_delay = critical_on_gpio = show_on_button = false;
    m_is_a_btn_release = m_is_b_btn_release = m_is_a_btn_press = m_is_b_btn_press = m_is_btn_long_press = false;
}
static void finish_zero_health(void) {
    for (unsigned blink = 0; blink < 2; blink++) {
        advance(179); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_ON);
        advance(1); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_OFF);
        advance(139); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_OFF);
        advance(1);
    }
    assert(m_battery_status_display_phase == BATTERY_DISPLAY_HOLD);
}
int main(void) {
    assert(!battery_level_is_ready() && percentage_batt_lvl == 0);
    m_lf_adc_callback = &m_bas; battery_level_meas_timeout_handler(NULL);
    assert(!battery_level_is_ready() && sample_calls == 0 && m_low_battery_count == 0);
    m_lf_adc_callback = NULL; adc_status = NRF_ERROR_BUSY;
    if (setjmp(adc_error) == 0) {
        battery_level_meas_timeout_handler(NULL); assert(0);
    }
    assert(!battery_level_is_ready() && notifications == 0 && m_low_battery_count == 0);
    adc_status = NRF_SUCCESS; adc_value = 0;
    show_battery();
    assert(delay_count == 0 && sample_calls == 1 && led_mask == 0);
    assert(m_battery_status_display_active && battery_status_display_is_initial());
    advance(99); assert(led_mask == 0);
    advance(1); assert(led_mask == 255 && color == RGB_RED && m_battery_status_display_leds == 8);
    advance(99); assert(led_mask == 255);
    advance(1); assert(led_mask == 0 && m_battery_status_display_leds == 0);
    off_requested = true; battery_status_display_sleep();
    assert(system_on_calls == 1 && system_off_calls == 0 && off_requested);
    advance(10000); /* Long pending wait: one frame only, no consumed hold time. */
    assert(battery_status_display_is_initial() && m_battery_status_display_active && led_mask == 255);
    battery_status_display_process(); assert(led_mask == 255);
    battery_level_meas_timeout_handler(NULL);
    assert(battery_level_is_ready() && percentage_batt_lvl == 0 && sample_calls == 2);
    assert(m_low_battery_count == 1 && rechecks == 1 && last_recheck == APP_TIMER_TICKS(1000));
    assert(!g_is_low_battery_shutdown && shutdowns == 0);
    advance(100);
    assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_ON && m_battery_status_display_target_leds == 0);
    assert(delay_count == 0 && color == RGB_RED && led_mask == 0 && idle_restarts == 0 && off_requested);
    finish_zero_health();
    assert(m_battery_status_display_started_at == now && idle_restarts == 1 && !off_requested);
    m_lf_adc_callback = &m_bas; battery_level_meas_timeout_handler(NULL);
    assert(battery_level_is_ready() && sample_calls == 2 && m_low_battery_count == 1);
    m_lf_adc_callback = NULL;
    advance(4999); assert(m_battery_status_display_active);
    advance(1); assert(!m_battery_status_display_active && led_mask == (1U << 3));
    show_battery(); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_ON);
    battery_level_meas_timeout_handler(NULL);
    assert(m_low_battery_count == 2 && g_is_low_battery_shutdown && shutdowns == 1 && rechecks == 1);
    unsigned old_delays = delay_count; show_battery(); assert(delay_count == old_delays);
    adc_value = 9300; battery_level_meas_timeout_handler(NULL);
    assert(percentage_batt_lvl > 0 && m_low_battery_count == 0 && !g_is_low_battery_shutdown);
    adc_value = 0; battery_level_meas_timeout_handler(NULL);
    assert(m_low_battery_count == 1 && rechecks == 2 && !g_is_low_battery_shutdown && shutdowns == 1);
    battery_level_meas_timeout_handler(NULL);
    assert(m_low_battery_count == 2 && g_is_low_battery_shutdown && shutdowns == 2);

    /* Real health/LED lookup, every health category, last 50ms, blink count and final-frame hold. */
    const uint8_t percents[] = {0, 10, 25, 50, 75, 100};
    const uint8_t targets[] = {0, 1, 2, 4, 6, 8};
    const uint8_t blinks[] = {2, 2, 1, 0, 0, 0};
    const uint8_t colors[] = {RGB_RED, RGB_RED, RGB_YELLOW, RGB_YELLOW, RGB_GREEN, RGB_CYAN};
    for (unsigned example = 0; example < sizeof(percents); example++) {
        reset_display(); m_battery_level_ready = true; percentage_batt_lvl = percents[example];
        unsigned old_idle = idle_restarts; show_battery();
        assert(m_battery_status_display_active && color == colors[example] && delay_count == 0);
        assert(m_battery_status_display_target_leds == targets[example]);
        assert(m_battery_status_display_blinks_remaining == blinks[example]);
        unsigned mask = (1U << targets[example]) - 1;
        if (targets[example]) {
            assert(led_mask == 1 && m_battery_status_display_leds == 1);
            for (unsigned led = 1; led < targets[example]; led++) {
                advance(49); assert(m_battery_status_display_leds == led);
                advance(1); assert(m_battery_status_display_leds == led + 1 && led_mask == (1U << (led + 1)) - 1);
            }
            advance(49); assert(m_battery_status_display_phase == BATTERY_DISPLAY_FILL && idle_restarts == old_idle);
            advance(1); /* The last LED also owns its full 50ms interval. */
        }
        for (unsigned blink = 0; blink < blinks[example]; blink++) {
            advance(179); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_ON && led_mask == mask);
            advance(1); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_OFF && led_mask == 0 && m_battery_status_display_leds == 0);
            advance(139); assert(m_battery_status_display_phase == BATTERY_DISPLAY_HEALTH_OFF && idle_restarts == old_idle);
            advance(1); assert(led_mask == mask && m_battery_status_display_leds == targets[example]);
        }
        assert(m_battery_status_display_phase == BATTERY_DISPLAY_HOLD && m_battery_status_display_started_at == now);
        assert(idle_restarts == old_idle + 1 && delay_count == 0);
        advance(4999); assert(m_battery_status_display_active);
        advance(1); assert(!m_battery_status_display_active);
    }
    /* Ready show invoked from a button must not rearm idle sleep from its early-return tail. */
    reset_display(); m_battery_level_ready = true; percentage_batt_lvl = 100;
    unsigned old_idle = idle_restarts; show_on_button = true; m_is_a_btn_release = true;
    button_press_process(); show_on_button = false;
    assert(button_actions == 1 && m_battery_status_display_phase == BATTERY_DISPLAY_FILL && idle_restarts == old_idle);
    button_actions = 0;

    /* Every initial phase and HOLD can be cancelled; visible LED count drives the old close. */
    for (battery_display_phase_t phase = BATTERY_DISPLAY_WAIT_OFF; phase <= BATTERY_DISPLAY_HOLD; phase++) {
        reset_display();
        if (phase >= BATTERY_DISPLAY_FILL) { m_battery_level_ready = true; percentage_batt_lvl = phase == BATTERY_DISPLAY_HOLD ? 100 : 10; }
        show_battery();
        if (phase == BATTERY_DISPLAY_WAIT_RED) advance(100);
        if (phase == BATTERY_DISPLAY_HEALTH_ON || phase == BATTERY_DISPLAY_HEALTH_OFF) advance(50);
        if (phase == BATTERY_DISPLAY_HEALTH_OFF) advance(180);
        if (phase == BATTERY_DISPLAY_HOLD) for (unsigned i = 0; i < 8; i++) advance(50);
        assert(m_battery_status_display_phase == phase);
        old_idle = idle_restarts; unsigned old_off = system_off_calls;
        off_requested = true; battery_status_display_sleep();
        if (phase != BATTERY_DISPLAY_HOLD) {
            assert(off_requested && system_off_calls == old_off);
            battery_status_display_restart_sleep(); assert(idle_restarts == old_idle);
        }
        unsigned visible = m_battery_status_display_leds;
        m_is_a_btn_release = m_is_b_btn_release = m_is_a_btn_press = m_is_b_btn_press = m_is_btn_long_press = true;
        button_press_process();
        assert(!m_battery_status_display_active && m_battery_status_display_phase == BATTERY_DISPLAY_IDLE);
        assert(led_mask == (1U << 3) && button_actions == 0 && delay_count == visible);
        assert(!m_is_a_btn_release && !m_is_b_btn_release && !m_is_btn_long_press);
        old_delays = delay_count; advance(1000); assert(delay_count == old_delays && led_mask == (1U << 3));
    }
    reset_display(); now = 0xFFFFFFU - 50; show_battery();
    advance(99); assert(led_mask == 0);
    advance(1); assert(led_mask == 255); /* RTC wrap in pending. */
    reset_display(); now = 0xFFFFFFU - 25; m_battery_level_ready = true; percentage_batt_lvl = 100; show_battery();
    advance(49); assert(m_battery_status_display_leds == 1);
    advance(1); assert(m_battery_status_display_leds == 2); /* RTC wrap in fill. */
    advance(10000); assert(m_battery_status_display_leds == 3 && battery_status_display_is_initial());
    battery_status_display_process(); assert(m_battery_status_display_leds == 3); /* No catch-up. */

    /* Critical shutdown bypasses every initial phase without advancing another frame. */
    for (battery_display_phase_t phase = BATTERY_DISPLAY_WAIT_OFF; phase <= BATTERY_DISPLAY_HEALTH_OFF; phase++) {
        m_battery_status_display_phase = phase; m_battery_status_display_active = true;
        g_is_low_battery_shutdown = true; off_requested = true;
        unsigned old_off = system_off_calls; old_idle = idle_restarts; old_delays = delay_count;
        battery_status_display_process(); battery_status_display_sleep();
        assert(m_battery_status_display_phase == phase && system_off_calls == old_off + 1 && idle_restarts == old_idle && delay_count == old_delays);
    }
    /* ADC IRQ during the final ON restoration must survive the hold timer tail. */
    reset_display(); battery_level_meas_timeout_handler(NULL); percentage_batt_lvl = 10; show_battery();
    advance(50); advance(180); advance(140); advance(180);
    old_idle = idle_restarts; critical_on_gpio = true; advance(140);
    assert(g_is_low_battery_shutdown && off_requested && idle_restarts == old_idle);
    assert(m_battery_status_display_started_at == now); /* Timestamp follows the final frame, including IRQ time. */
    /* The still-blocking close also retains a confirming IRQ's shutdown. */
    reset_display(); show_battery(); advance(100); battery_level_meas_timeout_handler(NULL);
    old_idle = idle_restarts; critical_during_delay = true; m_is_a_btn_release = true; button_press_process();
    assert(g_is_low_battery_shutdown && off_requested && idle_restarts == old_idle);
    for (unsigned point = IRQ_BEFORE_ENTER; point <= IRQ_AFTER_EXIT; point++) {
        reset_display(); battery_level_meas_timeout_handler(NULL);
        inject_critical = point; battery_status_display_restart_sleep(); inject_critical = IRQ_NONE;
        assert(g_is_low_battery_shutdown && off_requested && critical_depth == 0);
    }
    reset_display(); battery_level_meas_timeout_handler(NULL);
    m_is_a_btn_release = true; inject_critical = IRQ_DURING_REARM; button_press_process(); inject_critical = IRQ_NONE;
    assert(g_is_low_battery_shutdown && off_requested);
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
    constants = "".join(define(ble, name) for name in names) + define(sleep, "SLEEP_NO_BATTERY_SHUTDOWN") + define(sleep, "SLEEP_DELAY_MS_BUTTON_CLICK") + define(app, "BATTERY_STATUS_DISPLAY_DURATION_MS")
    globals_ = "".join(re.search(r"^.*\b" + name + r"\s*=.*;$", source, re.M)[0] + "\n"
                       for source, name in [(ble, "batt_lvl_in_milli_volts"), (ble, "percentage_batt_lvl"),
                                            (ble, "m_battery_level_ready"), (ble, "m_low_battery_count"),
                                            (app, "m_battery_status_display_active"),
                                            (app, "m_battery_status_display_phase"),
                                            (app, "m_battery_status_display_changed_at"),
                                            (app, "m_battery_status_display_target_leds"),
                                            (app, "m_battery_status_display_blinks_remaining"),
                                            (app, "m_battery_status_display_started_at"),
                                            (app, "m_battery_status_display_leds")])
    phases = re.search(r"typedef enum \{\s*BATTERY_DISPLAY_IDLE,.*?\} battery_display_phase_t;", app, re.S)[0] + "\n"
    code = (MOCKS.replace("/* FIRMWARE_CONSTANTS */", constants) + phases + globals_ +
            function(ble, "map_clamped") + function(ble, "BATVOL2PERCENT") +
            function(ble, "battery_level_is_ready") + function(ble, "battery_level_meas_timeout_handler") +
            function(app, "battery_status_display_restore_slot") +
            function(app, "battery_status_display_stop") + function(app, "battery_status_display_is_initial") +
            function(app, "battery_status_display_restart_sleep") + function(app, "battery_status_display_hold") +
            function(app, "battery_status_display_begin") + function(app, "show_battery") +
            function(app, "battery_status_display_process") + function(app, "battery_status_display_sleep") +
            function(app, "battery_status_display_cancel_on_button") +
            function(app, "battery_status_display_on_button_cancel") + function(app, "button_press_process") + CASES)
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
    print("Battery ADC: actual C initial animation/timing/hold/cancel/sleep, IRQ-safe shutdown and readiness passed (Ultra/Lite)")
