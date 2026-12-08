# Chameleon Ultra: ускорение reader, V6

Исследовательский fork [ChameleonUltra](https://github.com/RfidResearchGroup/ChameleonUltra).
Цель — ускорить поиск известных ключей MIFARE Classic из словаря в штатном GUI.
База: `5c99d4a39b424cc67ae82bbcfc8ba5ec8f69bf9c` (`v2.2.0-64-g5c99d4a`).
Проверенные исходники V6: `d36f074eee5ab4eecb4110d5a434620d0ba43997`.
Готовый проверенный [APP-only ZIP](https://github.com/SolverNA/ChameleonUltra/releases/download/reader-v6/ultra-fast-batch-v6.zip).
Исходники всех этапов: [теги исследования](https://github.com/SolverNA/ChameleonUltra/tags).
Лицензия и остальной код upstream сохранены; [общая документация](https://github.com/RfidResearchGroup/ChameleonUltra/wiki).

## Результат и границы

На одной и той же MIFARE Classic 1K штатный ChameleonUltraGUI на iPhone:
**около 21 → 2.7 с**, без плагина. Это замер пользователя секундомером только поиска ключей.
Программные измерения V6: USB, чанки по 20, словарь 22 ключа, пять запусков,
медиана **2.392614537 с**; Linux BLE, чанки по 32, пять запусков — **2.547622716 с**.
BLE с чанками 32 нельзя строго сравнивать со stock с чанками 20.
Результаты зависят от карты, порядка ключей, транспорта и размера чанка.
Контрольные PC-замеры V3–V6 выполнялись с `PYTHONHASHSEED=0`; к iPhone это не относится.

Проверено: 32/32 ключа в 10 запусках (5 USB + 5 BLE), 128 HALT/select-проб
без задержек ≥25 мс, восемь безопасных RAW-проверок, полный дамп 1024 байта
совпал со свежим контрольным дампом. Данные карты и словарь не публикуются.

## Этапы исследования

| Этап | Результат | Решение |
|---|---|---|
| Stock | iPhone ~21 с | Контрольная база |
| GUI-плагин | ~27 с | Отклонён; штатный 2012 уже передаёт пачки |
| V1 | iPhone ~11 с | Убраны reset после неверного ключа, сохранён Crypto1 |
| V2 | USB 4.26/4.22 с, затем 31/32 | **Отклонён, выполнен rollback** |
| V3 | iPhone 4.51 с | Точный RTC вместо счётчика с шагом 10 мс |
| V4 | Профиль фаз и калибровка | RAM snapshot, GET 2290, 96 байт |
| V5 | iPhone 3.61 с | IRQ/RTC race guard, batch auth 3 мс |
| V6 | iPhone 2.7 с | Дождаться TX-complete HALT, исправить RAW no-response |

Все версии, исходные коммиты, численные результаты и причины решений:
[benchmarks/history.json](benchmarks/history.json). История коммитов сохранена.
SPI уже работал на 8 МГц; SPI и NFC-частоты не повышались.
Сохраняются аппаратный Crypto1 для trailer и fallback с повторным выбором той же UID.
3 мс применяются только к batch-auth: калибровка выполнена на одной карте,
успешный вызов занимал до 2.136 мс; перед select/read возвращается прежний timeout
(обычно 25 мс). Это настройка с ограниченной проверкой совместимости.
TX-only ждёт TxIRq/ошибку с пределом 25 мс независимо от RAW RX timeout 0/1 мс.

## Сборка только приложения

Нужны Git, Docker и обычный **полный clone с тегами**, без `--depth` и linked worktree.
Из корня fork:

```sh
docker pull ghcr.io/rfidresearchgroup/chameleonultra-fw-builder@sha256:64fc299081453440d88dbc03b13cd39a63154830d62de744fb291f74c3fa9efc
./tools/reader/build.sh
```

Скрипт делает clean/build только `firmware/application` в закреплённом образе,
без сети, от UID/GID пользователя; root используется только для упаковки и chown ZIP.
Результат: `firmware/objects/ultra-dfu-app.zip` (Ultra HW 0, app version 1, SD requirement 0x0100).
Повторная сборка приложения побайтово совпала с приложением из проверенного пакета V6.
Не собираются bootloader/SoftDevice/settings/full image; прошивка устройства не запускается.
Используется публичный upstream `resource/dfu_key/chameleon.pem`.
Версия берётся от последнего коммита build inputs, а не README: для V6 это
`v2.2.0-71-gd36f074`. Изменённые и новые незакоммиченные build inputs отклоняются.

## Повторить измерение

Нужны Python 3 и зависимости официального CLI из `software/script/requirements.txt`.
Закройте GUI; положите свою Classic 1K, для которой словарь содержит все 32 ключа.
USB или заранее настроенный BLE serial bridge передаются как serial-port:

```sh
python3 tools/reader/benchmark.py --selfcheck
PYTHONHASHSEED=0 python3 tools/reader/benchmark.py <serial-port> <dictionary.txt> --expected-uid <UID> --chunk-size 20 --runs 3
python3 tools/reader/benchmark_dump.py <serial-port> <known-keys-dump.bin> --expected-uid <UID>
```

`benchmark_dump.py` сравнивает по 64 GET mode/version и чтение 64 блоков 2008.
Ключи берутся только из уже сохранённого 1024-байтного дампа Classic 1K; поиска ключей нет.
Отказы A и fallback на известный B своего сектора считаются отдельно. Дамп и ключи в JSON не выводятся.

GET 2290 — экспериментальная диагностика schema 1: 24 big-endian uint32, 96 байт,
RTC 16384 Гц. Benchmark проверяет capabilities, схему, batch ID, UID и результат 32/32.
В stdout идут только счётчики/времена/версия и hash seed; UID, ключи и сообщения ошибок CLI скрыты.
В `finally` восстанавливаются исходные reader mode/active slot и закрывается порт.
Wall — сумма RPC 2012; GET stats и контрольные scan в неё не входят. Toolbox ticks
не включают транспорт и внешние RF hooks. `--selfcheck` не открывает устройство.

## Где изменён код и что дальше

- `firmware/application/src/rfid/reader/hf/rc522.c`: RTC/IRQ и TX-complete.
- `firmware/application/src/rfid/reader/hf/mf1_toolbox.c/.h`: batch-цикл и RAM-профиль.
- `firmware/application/src/app_cmd.c`, `data_cmd.h`: GET 2290 и wire interface.
- `firmware/tests/test_mf1_batch.py`, `test_rc522_wait.py`: focused host-проверки.

Чтение с уже известными ключами **ещё не ускорено**: 64 RPC 2008 занимают примерно
2.60 с по USB и 9.60 с по Linux BLE. Пользователь позднее сообщил **17 с** чтения
данных с известными ключами; это отдельный ручной baseline следующего этапа.
Контроль 2026-12-08 с уже известными ключами: USB **2.599 с**, Linux BLE **9.604 с**,
по 64 успешных read без fallback. Даже GET версии по BLE занимает медиану **152 мс**,
как чтение блока; поэтому следующий эксперимент — общие BLE-параметры, затем RF-паузы.
Это один запуск на транспорт; фактический connection interval и причина 17 с на iPhone
пока не установлены. Bulk-read потребует отдельного изменения API и клиента.
Дробный auth timeout 2.5 мс (модель экономии ~0.17 с) отложен ради публикации и
общих reader-оптимизаций. Upstream PR — отдельно; настройку 3 мс нужно рассматривать
отдельно от общих исправлений и проверять на других картах.

**V7**, ветка `perf/ble-latency`: предпочтительный BLE-интервал 15–30 мс вместо
20–75 мс; отказ в смене параметров сохраняет соединение. Изменён только `ble_main.c`.
После APP-only обновления USB **2.600 с**, Linux BLE **5.758 с** вместо 9.604 с V6
(чтение данных, не поиск ключей). GET версии по BLE: медиана **152 → 61 мс**.
По одному запуску на транспорт: 64/64 read без fallback, 1024 байта и 21 запись
настроек совпали со свежим baseline. iPhone и другие карты пока не проверены.
Подробности и SHA-256 — в `benchmarks/history.json`; [пакет V7](https://github.com/SolverNA/ChameleonUltra/releases/tag/reader-v7), релиз V6 сохранён.
Потоковый режим потребует изменения GUI; пользователь не может обновить приложение
на iPhone, поэтому сейчас продолжаются совместимые изменения прошивки. Stream ещё не реализован.

**V8**, ветка `perf/read-reset-delay`: только чтение блока 2008 пропускает
вторую паузу reset 10 мс. Первая 10 мс, RF-on 8 мс и проверки чтения сохранены.
После APP-only обновления USB **1.955 с**, Linux BLE **3.838 с** (V7: 2.600/5.758 с).
По одному запуску: 64/64 read без fallback, 1024 байта и 21 запись настроек совпали
со свежим baseline. Focused host-check и сборка прошли. iPhone/другие карты не проверены.
Следующий этап — выбранный универсальный batch-RPC и Lua-плагин для текущего GUI.
