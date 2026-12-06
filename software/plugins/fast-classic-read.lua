local api = chameleon
local function hex(bytes)
    local parts = {}
    for _, value in ipairs(bytes) do
        parts[#parts + 1] = string.format("%02X", value)
    end
    return table.concat(parts)
end

if not api.device.connected() then
    api.ui.warning("Подключи Chameleon Ultra.")
    return
end

local dictionaries, choices = {}, {}
for _, dictionary in ipairs(api.dictionaries.list()) do
    if dictionary.keyLength == 12 and #dictionary.keys > 0 then
        dictionaries[#dictionaries + 1] = dictionary
        choices[#choices + 1] = tostring(#choices + 1) .. ". " .. dictionary.name
    end
end
assert(#dictionaries > 0, "Импортируй словарь шестибайтных ключей в приложение.")
local selected = choices[1]
if #choices > 1 then
    selected = api.ui.input("Словарь", {type = "choice", choices = choices})
    if selected == nil then return end
end
local dictionary
for i, choice in ipairs(choices) do
    if choice == selected then dictionary = dictionaries[i] end
end
assert(dictionary ~= nil, "Словарь не выбран.")
local keys, seen = {}, {}
for _, key in ipairs(dictionary.keys) do
    assert(#key == 6, "В словаре должен быть шестибайтный ключ.")
    for _, byte in ipairs(key) do
        assert(type(byte) == "number" and byte % 1 == 0 and byte >= 0 and byte <= 255,
            "Некорректный байт в словаре.")
    end
    local id = hex(key)
    if not seen[id] then
        seen[id] = true
        keys[#keys + 1] = key
    end
end
local supported = false
for _, command in ipairs(api.device.getDeviceCapabilities()) do
    if command == 2015 then supported = true end
end
assert(supported, "Прошивка не поддерживает пакетную проверку ключей (2015).")

local function find_key(block, key_type)
    -- Bound each batch to the GUI's default command timeout on stock firmware.
    for first = 1, #keys, 64 do
        local count = math.min(64, #keys - first + 1)
        local payload, candidates = {block, key_type, count}, {}
        for i = first, first + count - 1 do
            candidates[hex(keys[i])] = true
            for _, byte in ipairs(keys[i]) do payload[#payload + 1] = byte end
        end
        local response = api.device.raw(2015, payload)
        assert(response ~= nil, "Нет ответа от Chameleon.")
        if response.status == 0 then
            assert(#response.data == 7 and response.data[1] == 1,
                "Некорректный ответ проверки ключей.")
            local key = {}
            for i = 2, 7 do key[#key + 1] = response.data[i] end
            assert(candidates[hex(key)], "Устройство вернуло ключ вне отправленной пачки.")
            return key
        end
        assert(response.status == 6, "Проверка прервана, статус " .. tostring(response.status))
    end
    error("В словаре нет ключа для блока " .. tostring(block) .. ", тип " .. tostring(key_type))
end

local function read_block(block, key_type, key)
    local payload = {key_type, block}
    for _, byte in ipairs(key) do payload[#payload + 1] = byte end
    local response = api.device.raw(2008, payload)
    assert(response ~= nil, "Нет ответа при чтении блока " .. tostring(block))
    if response.status ~= 0 then return nil end
    assert(#response.data == 16, "Неполный блок " .. tostring(block))
    return response.data
end

local function readable_key_b(trailer)
    local c1 = math.floor(trailer[8] / 16)
    local c2, c3 = trailer[9] % 16, math.floor(trailer[9] / 16)
    assert(c1 + trailer[7] % 16 == 15
        and c2 + math.floor(trailer[7] / 16) == 15
        and c3 + trailer[8] % 16 == 15, "Повреждены биты доступа сектора.")
    return c1 < 8 and not (c2 >= 8 and c3 >= 8)
end

local original_mode = api.device.isReaderDeviceMode()
local ok, card = pcall(function()
    api.device.setReaderDeviceMode(true)
    local identity = api.device.scan14443aTag()
    assert(identity ~= nil, "Карта не найдена.")
    -- shortcut: 1K cards only; use the normal reader for other card capacities.
    assert(identity.sak == 8, "Этот плагин предназначен только для MIFARE Classic 1K.")
    local uid, data = hex(identity.uid), {}
    for sector = 0, 15 do
        api.ui.snackbar("Сектор " .. tostring(sector + 1) .. " / 16")
        local trailer_no = sector * 4 + 3
        local key_a = find_key(trailer_no, 96)
        local trailer = read_block(trailer_no, 96, key_a)
        assert(trailer ~= nil, "Не прочитан трейлер сектора " .. tostring(sector))
        local key_b
        if readable_key_b(trailer) then
            key_b = {}
            for i = 11, 16 do key_b[#key_b + 1] = trailer[i] end
        else
            key_b = find_key(trailer_no, 97)
        end
        for block = sector * 4, trailer_no - 1 do
            local bytes = read_block(block, 96, key_a)
            if bytes == nil then bytes = read_block(block, 97, key_b) end
            assert(bytes ~= nil, "Не прочитан блок " .. tostring(block))
            data[block + 1] = bytes
        end
        -- Key A and non-readable Key B are masked by the physical card.
        for i = 1, 6 do
            trailer[i], trailer[i + 10] = key_a[i], key_b[i]
        end
        data[trailer_no + 1] = trailer
    end
    local final_identity = api.device.scan14443aTag()
    assert(final_identity ~= nil and hex(final_identity.uid) == uid,
        "Карта потеряна или заменена. Результат не сохранён.")
    return {name = "Fast 1K " .. uid, uid = uid, tag = 1001,
        sak = identity.sak, atqa = identity.atqa, ats = identity.ats, data = data}
end)
local restored, restore_error = pcall(function()
    api.device.setReaderDeviceMode(original_mode)
end)
if not ok then error(card) end
assert(restored, tostring(restore_error))
api.cards.save(card)
api.ui.info("Прочитаны все 64 блока. Карта сохранена: " .. card.name)
