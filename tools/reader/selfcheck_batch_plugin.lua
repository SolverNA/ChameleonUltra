-- Synthetic offline API only; no hardware, card IDs or production credentials.
local source = arg[1] or "software/plugins/known-key-batch-read.lua"
local function copy(t)
    if type(t) ~= "table" then return t end
    local out = {}
    for key, value in pairs(t) do out[key] = copy(value) end
    return out
end
local function eq(a, b)
    if type(a) ~= type(b) then return false end
    if type(a) ~= "table" then return a == b end
    for k, v in pairs(a) do if not eq(v, b[k]) then return false end end
    for k in pairs(b) do if a[k] == nil then return false end end
    return true
end
local function put16(t, n)
    t[#t + 1], t[#t + 2] = math.floor(n / 256), n % 256
end
for _, scenario in ipairs({"ok", "fallback", "bad_b", "timeout", "truncated", "count", "command",
    "status", "short_block", "stop2", "trailing", "wrong_uid", "wrong_after", "not_reader",
    "cancel_selection", "unsupported", "missing_trailer", "export_padding", "old_firmware", "version", "uid7", "uid10"}) do
    local reference = {id = "synthetic-source", name = "Synthetic known-key card", tag = 1001,
        sak = 8, uid = "00000000", atqa = {0, 0}, ats = {}, data = {}}
    for block = 0, 63 do
        reference.data[block + 1] = {}
        for i = 1, 16 do reference.data[block + 1][i] = block end
        if block % 4 == 3 then
            for i = 1, 6 do
                reference.data[block + 1][i] = 160 + math.floor(block / 4)
                reference.data[block + 1][i + 10] = 176 + math.floor(block / 4)
            end
        end
    end
    if scenario == "missing_trailer" then reference.data[4] = {} end
    local uid_length = scenario == "uid7" and 7 or (scenario == "uid10" and 10 or 4)
    reference.uid = string.rep("00", uid_length)
    local original = copy(reference)
    local scans, saves, batches, updates, attempts = 0, 0, 0, 0, {}
    chameleon = {
        device = {
            connected = function() return true end,
            isReaderDeviceMode = function() return scenario ~= "not_reader" end,
            getDeviceCapabilities = function() return scenario == "unsupported" and {} or {1990} end,
            scan14443aTag = function()
                scans = scans + 1
                local wrong = scenario == "wrong_uid" or (scenario == "wrong_after" and scans == 2)
                local uid = {}
                for i = 1, uid_length do uid[i] = (i == 1 and wrong) and 1 or 0 end
                return {uid = uid, sak = 8, atqa = {0, 0}, ats = {}}
            end,
            raw = function(command, payload)
                assert(command == 1990 and payload[1] == 2 and payload[2] <= 4 and payload[3] == uid_length)
                for i = 1, uid_length do assert(payload[3 + i] == 0) end
                batches = batches + 1
                if scenario == "old_firmware" then return {command = command, status = 96, data = {}} end
                local start = 4 + uid_length
                if payload[start] == 3 and payload[start + 1] == 234 then
                    assert(batches == 1 and scans == 0 and payload[2] == 1 and #payload == start + 3)
                    return {command = command, status = 104, data = {2, 1, 1, 0, 3, 234, 0, 104, 0, 1, 1}}
                end
                if scenario == "timeout" then error("synthetic timeout") end
                local response, count, offset, failed = {2, payload[2], 0, 0}, 0, start, false
                for _ = 1, payload[2] do
                    assert(payload[offset] == 7 and payload[offset + 1] == 216
                        and payload[offset + 2] == 0 and payload[offset + 3] == 8)
                    local kind, block = payload[offset + 4], payload[offset + 5]
                    local sector = math.floor(block / 4)
                    for i = 1, 6 do assert(payload[offset + 5 + i] == (kind == 96 and 160 or 176) + sector) end
                    offset, count = offset + 12, count + 1
                    local status = 0
                    if (scenario == "fallback" or scenario == "bad_b") and block == 5
                        and (kind == 96 or scenario == "bad_b") then status = 6 end
                    if scenario == "fallback" and block == 6 and kind == 97 then status = 6 end
                    attempts[#attempts + 1] = {block, kind, status}
                    put16(response, 2008); put16(response, status); put16(response, status == 0 and 16 or 0)
                    if status == 0 then for _ = 1, 16 do response[#response + 1] = block end end
                    if status ~= 0 then failed = true; break end
                end
                response[3], response[4] = count, failed and 1 or 0
                if scenario == "version" then response[1] = 1 end
                if scenario == "truncated" then response[#response] = nil end
                if scenario == "count" then response[2] = 32 end
                if scenario == "command" then response[6] = 215 end
                if scenario == "status" then response[8] = 6 end
                if scenario == "short_block" then response[10] = 15 end
                if scenario == "stop2" then response[4] = 2 end
                if scenario == "trailing" then response[#response + 1] = 0 end
                return {command = command, status = 104, data = response}
            end,
        },
        slots = {getActiveSlot = function() return 2 end},
        cards = {
            list = function() return {reference} end,
            encode = function(card, format)
                assert(card == reference and format == "bin")
                local exported = {}
                for _, block in ipairs(card.data) do for _, b in ipairs(block) do exported[#exported + 1] = b end end
                if scenario == "export_padding" then exported[#exported] = nil end
                return exported
            end,
            save = function(card)
                saves = saves + 1
                assert(card.id == nil and card.name ~= reference.name and #card.data == 64 and scans == 2)
                for block = 0, 63 do
                    assert(#card.data[block + 1] == 16)
                    for i = 1, 16 do
                        local expected = block
                        if block % 4 == 3 and i <= 6 then expected = 160 + math.floor(block / 4) end
                        if block % 4 == 3 and i >= 11 then expected = 176 + math.floor(block / 4) end
                        assert(card.data[block + 1][i] == expected)
                    end
                end
            end,
        },
        ui = {
            input = function(_, options) if scenario == "cancel_selection" then return nil end; return options.choices[1] end,
            snackbar = function() updates = updates + 1 end,
            info = function() end,
        },
    }
    local ok, failure = pcall(dofile, source)
    local success = scenario == "ok" or scenario == "fallback" or scenario == "uid7" or scenario == "uid10"
    assert(ok == (success or scenario == "cancel_selection"), scenario)
    assert(saves == (success and 1 or 0) and eq(reference, original), scenario)
    if success then
        local successful, seen = 0, {}
        for _, attempt in ipairs(attempts) do
            if attempt[3] == 0 then
                assert(not seen[attempt[1]])
                seen[attempt[1]], successful = true, successful + 1
            end
        end
        assert(successful == 64 and updates == batches - 1 - (scenario == "fallback" and 1 or 0))
        if scenario == "fallback" then
            local sector = {}
            for _, attempt in ipairs(attempts) do if attempt[1] >= 4 and attempt[1] <= 7 then sector[#sector + 1] = attempt end end
            assert(eq(sector, {{4, 96, 0}, {5, 96, 6}, {5, 97, 0}, {6, 96, 0}, {7, 96, 0}}))
        end
    end
    if scenario == "timeout" then assert(batches == 2 and #attempts == 0) end
    if scenario == "old_firmware" then
        assert(batches == 1 and scans == 0 and #attempts == 0 and string.find(failure, "формат 2", 1, true))
    end
end
print("batch plugin selfcheck passed")
