"""Exercise actual battery LED/ADC/UI functions without firmware or hardware."""
import os
import re
from pathlib import Path
import subprocess
import tempfile

SRC = Path(__file__).resolve().parents[1] / "application/src"


def function(source, name):
    match = re.search(r"^[A-Za-z_][^;\n]*\b" + re.escape(name) + r"\([^;]*?\)\s*\{", source, re.M)
    assert match, name
    start = match.start()
    opening = source.index("{", start)
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end] + "\n"


MOCKS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#define RGB_LIST_NUM 8
#define RGB_RED 0
#define RGB_CYAN 5
#define APP_TIMER_TICKS(ms) (((uint32_t)(ms) * 16384U + 500U) / 1000U)
#define RTC_MASK 0xFFFFFFU
static uint32_t now;
static uint32_t app_timer_cnt_get(void) { return now; }
static uint32_t app_timer_cnt_diff_compute(uint32_t a, uint32_t b) { return (a - b) & RTC_MASK; }
static uint32_t pins[8] = {0, 1, 2, 3, 4, 5, 6, 7};
static unsigned lit, color, writes, stopped, restored, usb_draws;
static uint32_t *hw_get_led_array(void) { return pins; }
static void nrf_gpio_pin_set(uint32_t pin) { assert(pin < 8); lit |= 1U << pin; writes++; }
static void nrf_gpio_pin_clear(uint32_t pin) { assert(pin < 8); lit &= ~(1U << pin); writes++; }
static void set_slot_light_color(uint8_t c) { color = c; writes++; }
static int pwm0_ins;
static uint8_t rgb_marquee_usb_idle_step, rgb_marquee_usb_open_step;
static void nrfx_pwm_stop(void *p, bool wait) { (void)p; (void)wait; stopped++; }
static void nrfx_pwm_uninit(void *p) { (void)p; }
void rgb_marquee_battery_cancel(void);
static bool m_is_field_on, g_usb_port_opened, g_usb_led_marquee_enable = true;
static uint8_t tag_emulation_get_slot(void) { return 3; }
static uint8_t get_color_by_slot(uint8_t slot) { assert(slot == 3); return 2; }
static void light_up_by_slot(void) { restored++; lit = 1U << 3; }
static int usb_status = 1;
#define NRFX_POWER_USB_STATE_DISCONNECTED 0
#define SettingsAnimationModeSymmetric 1
static int nrfx_power_usbstatus_get(void) { return usb_status; }
static uint8_t settings_get_animation_config(void) { return 0; }
static bool rgb_marquee_is_enabled(void) { return g_usb_led_marquee_enable; }
static void rgb_marquee_usb_open_symmetric(uint8_t c) { (void)c; usb_draws++; }
static void rgb_marquee_usb_open_sweep(uint8_t c, uint8_t d) { (void)c; (void)d; usb_draws++; }
static void rgb_marquee_usb_idle(void) { usb_draws++; }
static void rgb_marquee_slot_switch(uint8_t a, uint8_t b, uint8_t c, uint8_t d);
#define UNUSED_PARAMETER(x) ((void)(x))
#define NRF_LOG_INFO(...) ((void)0)
#define NRF_SUCCESS 0
#define NRF_ERROR_INVALID_STATE 1
#define NRF_ERROR_RESOURCES 2
#define NRF_ERROR_BUSY 3
#define NRF_ERROR_FORBIDDEN 4
#define BLE_ERROR_GATTS_SYS_ATTR_MISSING 5
#define BLE_CONN_HANDLE_ALL 0xFFFF
#define SLEEP_NO_BATTERY_SHUTDOWN 1
#define ADC_CHANNEL 0
#define ADC_RESULT_IN_MILLI_VOLTS(x) (x)
#define APP_ERROR_CHECK(x) assert((x) == NRF_SUCCESS)
#define APP_ERROR_HANDLER(x) assert(!(x))
typedef uint32_t ret_code_t;
typedef int16_t nrf_saadc_value_t;
static void *m_lf_adc_callback;
static int m_bas;
static uint16_t batt_lvl_in_milli_volts;
static volatile uint8_t percentage_batt_lvl;
static bool g_is_low_battery_shutdown;
static unsigned samples, notifications, shutdown_requests;
static uint8_t sample_percent;
bool battery_level_is_ready(void);
static ret_code_t nrfx_saadc_sample_convert(unsigned channel, nrf_saadc_value_t *out) {
    assert(channel == 0); samples++; *out = 3800; return NRF_SUCCESS;
}
static uint8_t BATVOL2PERCENT(uint16_t voltage) { assert(voltage == 3900); return sample_percent; }
static ret_code_t ble_bas_battery_level_update(void *bas, uint8_t pct, uint16_t handle) {
    assert(bas == &m_bas && handle == BLE_CONN_HANDLE_ALL);
    assert(battery_level_is_ready() && pct == percentage_batt_lvl); notifications++;
    return NRF_SUCCESS;
}
static void sleep_timer_start(unsigned delay) { assert(delay == 1); shutdown_requests++; }
'''

CASES = r'''
static void rgb_marquee_slot_switch(uint8_t a, uint8_t b, uint8_t c, uint8_t d) {
    (void)a; (void)b; (void)c; (void)d; assert(!rgb_marquee_battery_is_active());
}
static void advance(unsigned ms, bool ready, uint8_t pct) {
    now = (now + APP_TIMER_TICKS(ms)) & RTC_MASK;
    rgb_marquee_battery_process(now, ready, pct);
}
int main(void) {
    /* Neither the initial zero nor an LF-skipped sample is valid battery data. */
    assert(!battery_level_is_ready() && percentage_batt_lvl == 0);
    m_lf_adc_callback = &m_bas;
    battery_level_meas_timeout_handler(NULL);
    assert(samples == 0 && !battery_level_is_ready());
    show_battery();
    assert(rgb_marquee_battery_is_active() && lit == 0);
    unsigned before = writes;
    for (unsigned i = 0; i < 1000; i++) rgb_marquee_battery_process(now, false, 0);
    assert(writes == before);
    advance(99, false, 0); assert(lit == 0);
    advance(1, false, 0); assert(lit == 255 && color == RGB_RED);
    advance(99, false, 0); assert(lit == 255);
    advance(1, false, 0); assert(lit == 0);
    /* Zero is a valid sample, and the original low-battery shutdown still runs. */
    m_lf_adc_callback = NULL; sample_percent = 0;
    battery_level_meas_timeout_handler(NULL);
    assert(battery_level_is_ready() && samples == 1 && notifications == 1);
    assert(g_is_low_battery_shutdown && shutdown_requests == 1);
    advance(100, true, 0); assert(lit == 255 && color == RGB_RED);
    advance(100, true, 0); assert(lit == 1 && color == RGB_CYAN);
    advance(50, true, 0); assert(m_battery_display.phase == BATTERY_HOLD);
    before = writes;
    for (unsigned i = 0; i < 1000; i++) advance(100, true, 100);
    assert(writes == before && lit == 1); /* HOLD retains its snapshot. */
    sample_percent = 100; battery_level_meas_timeout_handler(NULL);
    assert(!g_is_low_battery_shutdown && shutdown_requests == 1);
    m_lf_adc_callback = &m_bas; battery_level_meas_timeout_handler(NULL);
    assert(battery_level_is_ready() && percentage_batt_lvl == 100 && samples == 2);
    m_lf_adc_callback = NULL;

    /* Full display: first LED immediately, then 50ms per LED including final hold. */
    rgb_marquee_battery_start(now, true, 100);
    assert(lit == 1 && color == RGB_CYAN);
    for (unsigned i = 1; i < 8; i++) {
        advance(49, true, 100); assert(lit == (1U << i) - 1);
        advance(1, true, 100); assert(lit == (1U << (i + 1)) - 1);
    }
    advance(50, true, 100); assert(m_battery_display.phase == BATTERY_HOLD);
    /* Wrap-safe timing and no catch-up loop after a long main-loop operation. */
    now = RTC_MASK - APP_TIMER_TICKS(40);
    rgb_marquee_battery_start(now, false, 0);
    advance(99, false, 0); assert(lit == 0);
    advance(1, false, 0); assert(lit == 255);
    advance(10000, true, 100);
    assert(m_battery_display.phase == BATTERY_FILL && lit == 1);
    rgb_marquee_battery_process(now, true, 100); assert(lit == 1);

    /* Cancellation in every phase stops future writes and does not repaint its successor. */
    for (unsigned phase = 0; phase < 4; phase++) {
        rgb_marquee_battery_start(now, phase >= 2, 100);
        if (phase == 1) advance(100, false, 0);
        if (phase == 3) for (unsigned i = 0; i < 8; i++) advance(50, true, 100);
        rgb_marquee_battery_cancel(); before = writes;
        for (unsigned i = 0; i < 10; i++) advance(100, true, 100);
        assert(!rgb_marquee_battery_is_active() && writes == before);
    }
    /* Generic action cancellation restores the base slot once, before its new animation. */
    rgb_marquee_battery_start(now, true, 100);
    unsigned old_restored = restored;
    cancel_battery_display(); assert(restored == old_restored + 1 && lit == 8 && color == 2);
    before = writes; cancel_battery_display(); assert(writes == before && restored == old_restored + 1);
    rgb_marquee_battery_start(now, true, 100); apply_slot_change(3, 3);
    assert(!rgb_marquee_battery_is_active());
    /* USB must drop its previous ownership without stopping or restoring over battery LEDs. */
    blink_usb_led_status(); assert(usb_draws == 1);
    show_battery(); before = writes; old_restored = restored; unsigned old_stopped = stopped;
    g_usb_led_marquee_enable = false; blink_usb_led_status();
    assert(writes == before && restored == old_restored && stopped == old_stopped);
    rgb_marquee_battery_cancel(); blink_usb_led_status();
    assert(restored == old_restored && stopped == old_stopped);
    g_usb_led_marquee_enable = true; blink_usb_led_status(); assert(usb_draws == 2);
    /* Active field generator has priority: show_battery cannot touch LEDs or RF state. */
    rgb_marquee_battery_cancel(); m_is_field_on = true;
    before = writes; old_stopped = stopped; show_battery();
    assert(m_is_field_on && !rgb_marquee_battery_is_active() && writes == before && stopped == old_stopped);
    return 0;
}
'''


def main():
    rgb = (SRC / "rgb_marquee.c").read_text()
    ble = (SRC / "ble_main.c").read_text()
    app = (SRC / "app_main.c").read_text()
    rfid = (SRC / "rfid_main.c").read_text()
    cmd = (SRC / "app_cmd.c").read_text()
    # Lifecycle hooks run before their action; these large unrelated actions stay out of the mock.
    for source, name, first in [
        (app, "system_off_enter", "rgb_marquee_battery_cancel();"),
        (app, "run_button_function_by_settings", "cancel_battery_display();"),
        (rfid, "reader_mode_enter", "cancel_battery_display();"),
        (rfid, "tag_mode_enter", "cancel_battery_display();"),
        (cmd, "before_reader_run", "cancel_battery_display();"),
    ]:
        assert function(source, name).split("{", 1)[1].lstrip().startswith(first)
    assert "rgb_marquee_battery_process(" in function(app, "main")
    assert "bsp_delay" not in function(app, "show_battery")
    assert "rgb_marquee_battery_cancel();" in function(rgb, "rgb_marquee_reset")
    start = rgb.index("// Main-loop owned;")
    battery = rgb[start:rgb.index("// Brightness to PWM value", start)]
    ready = "static volatile bool m_battery_level_ready = false;\n" + function(ble, "battery_level_is_ready")
    code = (MOCKS + ready + function(rgb, "rgb_marquee_stop") + battery +
            function(ble, "battery_level_meas_timeout_handler") + function(app, "show_battery") +
            function(rfid, "cancel_battery_display") + function(rfid, "apply_slot_change") +
            function(app, "blink_usb_led_status") + CASES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source, binary = root / "battery.c", root / "battery-test"
        source.write_text(code)
        subprocess.run([os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        str(source), "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
    print("Battery display: actual C readiness, zero%, timing/wrap, HOLD/cancel, USB ownership and field priority passed")


if __name__ == "__main__":
    main()
