local source = arg[1] or "software/plugins/fast-classic-read.lua"
local function run(options)
    options = options or {}
    local saved, mode, calls, infos = nil, false, 0, 0
    local key_a, key_b = {1, 2, 3, 4, 5, 6}, {7, 8, 9, 10, 11, 12}
    local scans = 0
    local api = {
        ui = {warning = function() end, snackbar = function() end,
            input = function() return nil end, info = function() infos = infos + 1 end},
        dictionaries = {list = function()
            local keys = options.keys or {key_a, key_b, key_a}
            return {{name = "Test", keyLength = 12, keys = keys}}
        end},
        cards = {save = function(card) saved = card end},
        device = {
            connected = function() return true end,
            getDeviceCapabilities = function() return options.unsupported and {} or {2015} end,
            isReaderDeviceMode = function() return mode end,
            setReaderDeviceMode = function(value) mode = value end,
            scan14443aTag = function()
                scans = scans + 1
                if options.absent then return nil end
                local uid = options.changed and scans > 1 and {9, 9, 9, 9} or {1, 2, 3, 4}
                return {uid = uid, sak = 8, atqa = {4, 0}, ats = {}}
            end,
            raw = function(command, payload)
                if command == 2015 then
                    calls = calls + 1
                    assert(payload[3] <= 64 and #payload == 3 + 6 * payload[3])
                    local wanted = payload[2] == 96 and key_a or key_b
                    if options.missing_b and payload[2] == 97 then return {status = 6, data = {}} end
                    for first = 4, #payload, 6 do
                        local match = true
                        for i = 1, 6 do
                            if payload[first + i - 1] ~= wanted[i] then match = false end
                        end
                        if match then return {status = 0, data = {1, table.unpack(wanted)}} end
                    end
                    return {status = 6, data = {}}
                end
                assert(command == 2008 and #payload == 8)
                if options.unreadable then return {status = 6, data = {}} end
                if options.fallback and payload[2] % 4 ~= 3 and payload[1] == 96 then
                    return {status = 6, data = {}}
                end
                if options.truncated then return {status = 0, data = {1}} end
                local data = {}
                for i = 1, 16 do data[i] = payload[2] end
                if payload[2] % 4 == 3 then
                    data[7], data[8], data[9] = 127, 7, 136
                    if options.readable_b then
                        data[7], data[8], data[9] = 255, 7, 128
                        for i = 11, 16 do data[i] = 0 end
                    end
                    if options.bad_access then data[7] = 0 end
                end
                return {status = 0, data = data}
            end,
        },
    }
    local chunk = assert(loadfile(source, "t", setmetatable({chameleon = api}, {__index = _G})))
    local ok, err = pcall(chunk)
    assert(mode == false, "Reader mode was not restored")
    return ok, saved, calls, infos, err
end

local ok, card, calls, infos = run()
assert(ok and card and #card.data == 64 and calls == 32 and infos == 1)
assert(card.id == nil and card.uid == "01020304" and card.tag == 1001)
assert(card.data[4][1] == 1 and card.data[4][16] == 12)
ok, card, calls = run({readable_b = true})
assert(ok and card and calls == 16 and card.data[4][16] == 0)
ok, card = run({fallback = true})
assert(ok and card and #card.data == 64)
local many_keys = {}
for i = 1, 70 do many_keys[i] = {128, 0, 0, 0, 0, i} end
many_keys[71], many_keys[72] = {1, 2, 3, 4, 5, 6}, {7, 8, 9, 10, 11, 12}
ok, card, calls = run({keys = many_keys})
assert(ok and card and calls == 64, "Dictionary chunking failed")
for _, options in ipairs({{absent = true}, {unreadable = true}, {truncated = true},
    {changed = true}, {unsupported = true}, {bad_access = true}, {missing_b = true}}) do
    local result = {run(options)}
    assert(not result[1] and result[2] == nil and result[4] == 0, "Incomplete card was saved")
end
print("Fast Classic reader: all checks passed")
