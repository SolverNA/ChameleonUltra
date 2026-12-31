local api = chameleon
local BATCH, READ, SUCCESS, CHUNK = 1990, 2008, 104, 4
local function bytes(value, length)
    assert(type(value) == "table" and (length == nil or #value == length), "Incomplete data.\nНеполные данные.")
    for _, byte in ipairs(value) do
        assert(type(byte) == "number" and byte % 1 == 0 and byte >= 0 and byte <= 255,
            "Invalid byte.\nНекорректный байт.")
    end
    return value
end
local function hex(value)
    local parts = {}
    for _, byte in ipairs(bytes(value)) do parts[#parts + 1] = string.format("%02X", byte) end
    return table.concat(parts)
end
local function u16(value, offset)
    return value[offset] * 256 + value[offset + 1]
end
local function append(target, source)
    for _, byte in ipairs(source) do target[#target + 1] = byte end
end

if not api.device.connected() then
    api.ui.warning("Connect your Chameleon Ultra.\nПодключи Chameleon Ultra.")
    return
end
-- GUI Stop kills Lua before cleanup can run; keep the existing mode untouched.
assert(api.device.isReaderDeviceMode(), "Enable reader mode in the GUI, then run the plugin.\nСначала включи режим чтения в GUI, затем запусти плагин.")
local supported = false
for _, command in ipairs(api.device.getDeviceCapabilities()) do
    if command == BATCH then supported = true end
end
assert(supported, "The firmware does not support batch reading. Update the device firmware.\nПрошивка не поддерживает пакетное чтение. Обнови прошивку устройства.")
local cards, choices = {}, {}
for _, card in ipairs(api.cards.list()) do
    if card.tag == 1001 and card.sak == 8 then
        cards[#cards + 1] = card
        choices[#choices + 1] = tostring(#choices + 1) .. ". " .. card.name
    end
end
assert(#cards > 0, "A saved Classic 1K card with already known A/B keys for every sector is required.\nНужна сохранённая Classic 1K с уже известными ключами A/B всех секторов.")
local selected = api.ui.input("Saved card with known keys\nСохранённая карта с известными ключами", {type = "choice", choices = choices})
if selected == nil then return end
local reference
for i, choice in ipairs(choices) do
    if selected == choice then reference = cards[i] end
end
assert(reference ~= nil, "No card selected.\nКарта не выбрана.")
assert(type(reference.data) == "table" and #reference.data == 64, "A complete saved Classic 1K card is required.\nНужна полная сохранённая Classic 1K.")
for _, block in ipairs(reference.data) do bytes(block, 16) end
local exported = bytes(api.cards.encode(reference, "bin"), 1024)
local keys = {}
for sector = 0, 15 do
    keys[sector + 1] = {a = {}, b = {}}
    for i = 1, 6 do
        keys[sector + 1].a[i] = exported[sector * 64 + 48 + i]
        keys[sector + 1].b[i] = exported[sector * 64 + 58 + i]
    end
end
local expected_uid = string.upper(string.gsub(reference.uid, "%s", ""))
assert((#expected_uid == 8 or #expected_uid == 14 or #expected_uid == 20)
    and string.match(expected_uid, "^[0-9A-F]+$"), "Invalid UID in the saved card.\nНекорректный UID сохранённой карты.")
local uid_bytes = {}
for i = 1, #expected_uid, 2 do
    uid_bytes[#uid_bytes + 1] = tonumber(string.sub(expected_uid, i, i + 1), 16)
end
local function guard()
    local identity = api.device.scan14443aTag()
    assert(identity ~= nil and identity.sak == 8 and hex(identity.uid) == expected_uid,
        "The card was removed or replaced. The result was not saved.\nКарта потеряна или заменена. Результат не сохранён.")
    return identity
end
local slot = api.slots.getActiveSlot()

local function batch(operations)
    assert(#operations >= 1 and #operations <= CHUNK, "Invalid batch size.\nНекорректный размер пакета.")
    local payload = {2, #operations, #uid_bytes}
    append(payload, uid_bytes)
    for _, operation in ipairs(operations) do
        if operation.command == 1002 then
            append(payload, {3, 234, 0, 0})
        else
            append(payload, {7, 216, 0, 8, operation.kind, operation.block})
            append(payload, operation.key)
        end
    end
    -- Four reads use at most 61 payload bytes with a 10-byte UID; GUI timeout is 5s.
    local ok, response = pcall(api.device.raw, BATCH, payload)
    assert(ok and response ~= nil, "The device did not respond. Reading will not be retried; reconnect the device.\nУстройство не ответило. Повторного чтения нет; переподключи устройство.")
    assert(response.command == BATCH, "The device replied to a different command.\nУстройство вернуло ответ на другую команду.")
    assert(response.status ~= 96, "Firmware with sector-session reading support (format 2) is required. Update the device firmware.\nНужна прошивка с поддержкой чтения по секторам (формат 2). Обнови прошивку устройства.")
    assert(response.status == SUCCESS, "The device rejected the batch read.\nУстройство отклонило пакетное чтение.")
    local value = bytes(response.data)
    assert(#value >= 4 and #value <= 4096 and value[1] == 2 and value[2] == #operations,
        "Invalid batch-read header.\nНекорректный заголовок пакетного чтения.")
    local executed, stop, offset, results = value[3], value[4], 5, {}
    assert(executed >= 1 and executed <= #operations and (stop == 0 or stop == 1 or stop == 2)
        and (stop ~= 0 or executed == #operations), "Invalid batch-read count.\nНекорректный счётчик пакетного чтения.")
    for index = 1, executed do
        assert(offset + 5 <= #value, "Truncated batch-read result.\nОбрезан результат пакетного чтения.")
        local command, status, length = u16(value, offset), u16(value, offset + 2), u16(value, offset + 4)
        offset = offset + 6
        local expected_command = operations[index].command or READ
        local expected_status = expected_command == READ and 0 or SUCCESS
        local expected_length = expected_command == READ and 16 or 1
        assert(command == expected_command and length <= expected_length and offset + length - 1 <= #value,
            "Invalid batch-read result.\nНекорректный результат пакетного чтения.")
        local failed = status ~= expected_status
        assert(failed == (stop ~= 0 and index == executed), "Invalid batch-read stop condition.\nНекорректная остановка пакетного чтения.")
        assert(failed or length == expected_length, "Incomplete batch-read block.\nНеполный блок пакетного чтения.")
        local data = {}
        for i = offset, offset + length - 1 do data[#data + 1] = value[i] end
        offset = offset + length
        results[index] = {status = status, data = data}
    end
    assert(offset == #value + 1 and stop ~= 2, "Internal batch-read error. The result was not saved.\nВнутренняя ошибка пакетного чтения. Результат не сохранён.")
    return results
end

-- A GET-only probe rejects old firmware before any card operation and opens no RF session.
local probe = batch({{command = 1002}})
assert(#probe == 1 and probe[1].status == SUCCESS and probe[1].data[1] == 1,
    "The device must remain in reader mode.\nУстройство должно оставаться в режиме чтения.")
local identity = guard()
local data, next_block, completed = {}, 0, 0
while next_block < 64 do
    local operations = {}
    for block = next_block, math.min(63, next_block + CHUNK - 1) do
        local sector = keys[math.floor(block / 4) + 1]
        operations[#operations + 1] = {block = block, kind = 96, key = sector.a}
    end
    local results = batch(operations)
    for index, result in ipairs(results) do
        local operation = operations[index]
        if result.status ~= 0 then
            assert(result.status == 6, "Could not read block " .. tostring(operation.block)
                .. ": status " .. tostring(result.status) .. "\nНе прочитан блок " .. tostring(operation.block)
                .. ": статус " .. tostring(result.status))
            local fallback = batch({{block = operation.block, kind = 97,
                key = keys[math.floor(operation.block / 4) + 1].b}})
            assert(#fallback == 1 and fallback[1].status == 0,
                "Could not read block " .. tostring(operation.block) .. " with saved Key B.\nНе прочитан блок сохранённым ключом B: " .. tostring(operation.block))
            result = fallback[1]
        end
        assert(data[operation.block + 1] == nil, "Duplicate batch-read block.\nПовторный блок пакетного чтения.")
        data[operation.block + 1] = result.data
        completed = completed + 1
        next_block = operation.block + 1
    end
    api.ui.snackbar("Blocks read: " .. tostring(completed) .. " / 64\nПрочитано блоков: " .. tostring(completed) .. " / 64")
end
assert(completed == 64 and #data == 64, "Incomplete card. The result was not saved.\nНеполная карта. Результат не сохранён.")
for sector = 0, 15 do
    local trailer, supplied = bytes(data[sector * 4 + 4], 16), keys[sector + 1]
    for i = 1, 6 do trailer[i], trailer[i + 10] = supplied.a[i], supplied.b[i] end
end
guard()
assert(api.device.isReaderDeviceMode() and api.slots.getActiveSlot() == slot,
    "The mode or active slot changed. The result was not saved.\nРежим или активный слот изменился. Результат не сохранён.")
local card = {name = reference.name .. " (batch read)", uid = expected_uid, tag = 1001,
    sak = identity.sak, atqa = identity.atqa, ats = identity.ats, data = data}
-- Omit the reference ID: cards.save creates a new entry and preserves the source.
api.cards.save(card)
api.ui.info("Read all 64 blocks. Created a new saved card: " .. card.name
    .. "\nПрочитаны все 64 блока. Создана новая сохранённая карта: " .. card.name)
