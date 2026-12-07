"""Exercise the actual RF wait functions with mocked RTC and RC522 registers."""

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
#include "app_status.h"
#define NRF_LOG_INFO(...) ((void)0)
/* RTC uses 32768 Hz / (prescaler + 1), with SDK rounding. */
#define APP_TIMER_TICKS(ms) (((uint32_t)(ms) * 16384 + 500) / 1000)
#define RTC_MASK 0xffffff
static uint16_t g_com_timeout_ms = 6;
static uint32_t rtc_start, elapsed, event_at;
static uint8_t event_irq, error, fifo_len, last_bits;
static unsigned fifo_reads, crypto_resets, startsend_clears, parity_restores;
static bool tx_model, saw_txwait, saw_transmit;
static uint32_t preempt_at;
static unsigned preemptions;

uint32_t app_timer_cnt_get(void) {
    if (preempt_at && elapsed == preempt_at) {
        elapsed += 20;
        preempt_at = 0;
        preemptions++;
    }
    return (rtc_start + elapsed) & RTC_MASK;
}
uint32_t app_timer_cnt_diff_compute(uint32_t to, uint32_t from) {
    return (to - from) & RTC_MASK;
}
uint8_t read_register_single(uint8_t reg) {
    switch (reg) {
        case ComIrqReg:
            elapsed += 10;
            assert(elapsed <= 1000); /* A broken deadline must fail, not hang. */
            if (tx_model) {
                saw_txwait |= elapsed < 30;
                saw_transmit |= elapsed >= 30 && elapsed < event_at;
            }
            return elapsed >= event_at ? event_irq : 0;
        /* StartSend can still be in TxWait; it is not evidence that TX finished. */
        case Status2Reg: return elapsed < 30 ? 2 : (elapsed < event_at ? 3 : 0);
        case ErrorReg: return error;
        case FIFOLevelReg: return fifo_len;
        case Control522Reg: return last_bits;
        default: assert(0); return 0;
    }
}
void write_register_single(uint8_t reg, uint8_t value) { (void)reg; (void)value; }
void clear_register_mask(uint8_t reg, uint8_t mask) {
    if (reg == Status2Reg && mask == 8) crypto_resets++;
    if (reg == BitFramingReg && mask == 0x80) startsend_clears++;
    if (reg == MfRxReg && mask == 0x10) parity_restores++;
}
void set_register_mask(uint8_t reg, uint8_t mask) { (void)reg; (void)mask; }
void write_register_buffer(uint8_t reg, uint8_t *data, uint8_t len) {
    (void)reg; (void)data; (void)len;
}
void read_register_buffer(uint8_t reg, uint8_t *data, uint8_t len) {
    assert(reg == FIFODataReg && len <= 16);
    memset(data, 0xa5, len);
    fifo_reads++;
}
"""

CASES = r"""
static void reset_case(uint32_t start) {
    rtc_start = start;
    elapsed = fifo_reads = crypto_resets = startsend_clears = parity_restores = 0;
    tx_model = saw_txwait = saw_transmit = false;
    preempt_at = preemptions = 0;
    event_at = 10000; event_irq = error = last_bits = 0; fifo_len = 2;
}
static uint8_t run(unsigned variant, uint8_t cmd, uint16_t capacity,
                   uint16_t *bits, uint32_t flags) {
    uint8_t data[16] = {0};
    if (variant)
        return pcd_14a_reader_bytes_transfer_flags(cmd, data, 1, data, bits,
                                                  capacity, flags);
    return pcd_14a_reader_bytes_transfer(cmd, data, 1, data, bits, capacity);
}
static uint8_t run_tx(unsigned variant, uint16_t *bits, uint32_t flags) {
    uint8_t data[64] = {0};
    tx_model = true;
    if (variant)
        return pcd_14a_reader_bytes_transfer_flags(PCD_TRANSCEIVE, data, sizeof(data),
                                                  NULL, bits, 0, flags);
    return pcd_14a_reader_bytes_transfer(PCD_TRANSCEIVE, data, sizeof(data), NULL, bits, 0);
}
int main(void) {
    uint16_t bits;
    uint32_t starts[] = {0, 163, RTC_MASK - 30};
    for (unsigned variant = 0; variant < 2; variant++) {
      for (unsigned timeout = 3; timeout <= 6; timeout += 3) {
        g_com_timeout_ms = timeout;
        uint32_t deadline = APP_TIMER_TICKS(timeout);
        for (unsigned phase = 0; phase < sizeof(starts)/sizeof(starts[0]); phase++) {
            reset_case(starts[phase]); bits = 999;
            assert(run(variant, PCD_AUTHENT, 128, &bits, 0) == STATUS_HF_TAG_NO);
            assert(elapsed >= deadline && elapsed < deadline + 20);
            assert(bits == 0 && fifo_reads == 0 && crypto_resets == 1);

            /* A completed response wins when the final clock sample crosses the deadline. */
            reset_case(starts[phase]); event_at = ((deadline + 9) / 10) * 10; event_irq = 0x10;
            assert(run(variant, PCD_AUTHENT, 128, &bits, 0) == STATUS_HF_TAG_OK);
            assert(elapsed == event_at && bits == 0 && crypto_resets == 0);

            /* IRQ sampled before completion; preemption delays the RTC read past deadline. */
            uint32_t stale_irq_at = ((deadline - 1) / 10) * 10;
            uint8_t commands[] = {PCD_AUTHENT, PCD_TRANSCEIVE, PCD_AUTHENT, PCD_AUTHENT};
            uint8_t irqs[] = {0x10, 0x30, 2, 0};
            uint8_t results[] = {STATUS_HF_TAG_OK, STATUS_HF_TAG_OK,
                                 STATUS_HF_ERR_CRC, STATUS_HF_TAG_NO};
            for (unsigned i = 0; i < sizeof(commands); i++) {
                reset_case(starts[phase]); bits = 999;
                preempt_at = stale_irq_at; event_at = deadline - 3;
                event_irq = irqs[i]; error = 4;
                assert(run(variant, commands[i], 128, &bits, 0) == results[i]);
                assert(preemptions == 1 && elapsed == stale_irq_at + 30);
                assert(fifo_reads == (i == 1) && bits == (i == 1 ? 16 : 0));
                assert(crypto_resets == (i >= 2));
            }
            if (variant) {
                reset_case(starts[phase]); preempt_at = stale_irq_at;
                event_at = deadline - 3; event_irq = 2; error = 1;
                assert(run(variant, PCD_AUTHENT, 128, &bits,
                           PCD_TRANSMIT_FLAG_NO_RESET_MF_CRYPTO1_ON) == STATUS_MF_ERR_AUTH);
                assert(preemptions == 1 && crypto_resets == 0);
            }
        }
      }

        /* ErrIRq alone must end authentication immediately, with its original error. */
        uint8_t errors[] = {1, 2, 4, 8, 0x10};
        uint8_t statuses[] = {STATUS_MF_ERR_AUTH, STATUS_HF_ERR_PARITY,
            STATUS_HF_ERR_CRC, STATUS_HF_COLLISION, STATUS_HF_ERR_STAT};
        for (unsigned i = 0; i < sizeof(errors); i++) {
            reset_case(0); event_at = 20; event_irq = 2; error = errors[i];
            assert(run(variant, PCD_AUTHENT, 128, &bits, 0) == statuses[i]);
            assert(elapsed == 20 && bits == 0 && fifo_reads == 0 && crypto_resets == 1);
        }

        reset_case(0); event_at = 20; event_irq = 0x30; last_bits = 4;
        assert(run(variant, PCD_TRANSCEIVE, 128, &bits, 0) == STATUS_HF_TAG_OK);
        assert(bits == 12 && fifo_reads == 1 && crypto_resets == 0);

        reset_case(0); event_at = 20; event_irq = 0x30;
        assert(run(variant, PCD_TRANSCEIVE, 8, &bits, 0) == STATUS_HF_ERR_STAT);
        assert(bits == 0 && fifo_reads == 0 && crypto_resets == 1);

        reset_case(0); event_at = 20; event_irq = 0x32; error = 4;
        assert(run(variant, PCD_TRANSCEIVE, 128, &bits, 0) == STATUS_HF_ERR_CRC);
        assert(bits == 0 && fifo_reads == 0 && crypto_resets == 1);
    }
    /* TX-only follows TxWait -> Transmit -> TxIRq, independent of raw RX timeout. */
    for (unsigned variant = 0; variant < 2; variant++) {
        unsigned timeouts[] = {0, 1, 3, 25};
        for (unsigned i = 0; i < sizeof(timeouts)/sizeof(timeouts[0]); i++) {
            g_com_timeout_ms = timeouts[i];
            for (unsigned with_length = 0; with_length < 2; with_length++) {
                reset_case(0); bits = 999; event_at = 120; event_irq = 0x40;
                assert(run_tx(variant, with_length ? &bits : NULL, 0) == STATUS_HF_TAG_OK);
                assert(elapsed == 120 && saw_txwait && saw_transmit);
                assert(fifo_reads == 0 && crypto_resets == 0 && startsend_clears == 1);
                if (with_length) assert(bits == 0);
            }
        }
        /* A no-response transfer times out and preserves the existing cleanup flag. */
        for (unsigned keep_crypto = 0; keep_crypto <= variant; keep_crypto++) {
            uint32_t flags = keep_crypto ? PCD_TRANSMIT_FLAG_NO_RESET_MF_CRYPTO1_ON : 0;
            reset_case(0);
            assert(run_tx(variant, NULL, flags) == STATUS_HF_TAG_NO);
            assert(elapsed >= APP_TIMER_TICKS(DEF_COM_TIMEOUT));
            assert(elapsed < APP_TIMER_TICKS(DEF_COM_TIMEOUT) + 20);
            assert(fifo_reads == 0 && startsend_clears == 1 && crypto_resets == !keep_crypto);

            reset_case(0); event_at = 20; event_irq = 2; error = 4;
            assert(run_tx(variant, NULL, flags) == STATUS_HF_ERR_CRC);
            assert(elapsed == 20 && fifo_reads == 0 && startsend_clears == 1);
            assert(crypto_resets == !keep_crypto);
        }
        /* RX/Idle IRQ bits alone must not count as a completed transmission. */
        reset_case(0); event_at = 20; event_irq = 0x30;
        assert(run_tx(variant, NULL, 0) == STATUS_HF_TAG_NO);
        assert(elapsed >= APP_TIMER_TICKS(DEF_COM_TIMEOUT) && fifo_reads == 0);

        /* The IRQ/RTC preemption guard also covers a late completed TX, including wrap. */
        uint32_t deadline = APP_TIMER_TICKS(DEF_COM_TIMEOUT);
        uint32_t stale_irq_at = ((deadline - 1) / 10) * 10;
        for (unsigned phase = 0; phase < sizeof(starts)/sizeof(starts[0]); phase++) {
            reset_case(starts[phase]); preempt_at = stale_irq_at;
            event_at = deadline - 3; event_irq = 0x40;
            assert(run_tx(variant, NULL, 0) == STATUS_HF_TAG_OK);
            assert(preemptions == 1 && elapsed == stale_irq_at + 30);
            assert(fifo_reads == 0 && crypto_resets == 0 && startsend_clears == 1);
        }
        /* Receive-capable calls keep their configured 0/1 ms budget. */
        for (unsigned timeout = 0; timeout <= 1; timeout++) {
            g_com_timeout_ms = timeout;
            reset_case(0); event_at = 120; event_irq = 0x30;
            assert(run(variant, PCD_TRANSCEIVE, 128, &bits, 0) == STATUS_HF_TAG_NO);
            assert(elapsed < 40 && bits == 0 && fifo_reads == 0 && startsend_clears == 1);
        }
    }
    /* Partial-bit raw no-response propagates TX-only and still restores framing/parity. */
    for (unsigned with_length = 0; with_length < 2; with_length++) {
        uint8_t data = 0x52;
        reset_case(0); bits = 999; event_at = 120; event_irq = 0x40; tx_model = true;
        assert(pcd_14a_reader_bits_transfer(&data, 7, NULL, NULL, NULL,
                                           with_length ? &bits : NULL, 0) == STATUS_HF_TAG_OK);
        assert(elapsed == 120 && saw_txwait && saw_transmit && fifo_reads == 0);
        assert(startsend_clears == 1 && parity_restores == 1 && crypto_resets == 0);
        if (with_length) assert(bits == 0);
    }
    reset_case(0); event_at = 20; event_irq = 2; error = 1;
    assert(run(1, PCD_AUTHENT, 128, &bits, PCD_TRANSMIT_FLAG_NO_RESET_MF_CRYPTO1_ON)
           == STATUS_MF_ERR_AUTH);
    assert(crypto_resets == 0);
    return 0;
}
"""


def main():
    source = (HF / "rc522.c").read_text()
    functions = []
    for name in ("pcd_14a_reader_bytes_transfer", "pcd_14a_reader_bytes_transfer_flags",
                 "pcd_14a_reader_bits_transfer"):
        start = source.index(f"uint8_t {name}(")
        end = source.index("\n/**", start)
        functions.append(source[start:end])
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "netdata.h").write_text("#define PACKED __attribute__((packed))\n")
        (root / "cmsis_gcc.h").touch()
        test = root / "wait.c"
        test.write_text(MOCKS + "\n".join(functions) + CASES)
        binary = root / "wait-test"
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
             "-I", str(root), "-I", str(HF), "-I", str(FIRMWARE / "application/src"),
             str(test), "-o", str(binary)], check=True,
        )
        subprocess.run([str(binary)], check=True)
    print("RC522 waits: RX/auth deadlines, bounded TX-only, raw no-response, IRQ/RTC preemption, wrap, errors and cleanup flags passed")


if __name__ == "__main__":
    main()
