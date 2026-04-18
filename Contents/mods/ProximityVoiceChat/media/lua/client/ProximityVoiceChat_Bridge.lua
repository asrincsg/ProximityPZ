--[[
    ProximityVoiceChat_Bridge
    --------------------------------------------------------------------
    Two-way file bridge between Project Zomboid (Lua) and the external
    Companion desktop application that captures microphone audio and
    streams voice to other players.

    Lua -> Companion   (outgoing.json)
        Local player position, online peers and their positions, and
        current sandbox tuning values. The companion uses this to
        attenuate/pan voice per-peer based on in-game distance.

    Companion -> Lua   (incoming.json)
        The current microphone amplitude (0.0 - 1.0) and a voice-state
        flag ("silent" | "whisper" | "talk" | "shout"). Lua uses it to
        decide how loud an in-game sound to emit so zombies hear you.
--]]

ProximityVoiceChat = ProximityVoiceChat or {}
ProximityVoiceChat.Bridge = {}

local Bridge = ProximityVoiceChat.Bridge

local OUTGOING_FILE = "ProximityVoiceChat_outgoing.json"
local INCOMING_FILE = "ProximityVoiceChat_incoming.json"

-- ------------------------------------------------------------------
-- Tiny JSON encoder/decoder (PZ ships no json lib by default).
-- Only handles the subset we actually produce/consume.
-- ------------------------------------------------------------------

local function encode(value)
    local t = type(value)
    if t == "nil" then
        return "null"
    elseif t == "boolean" then
        return value and "true" or "false"
    elseif t == "number" then
        if value ~= value or value == math.huge or value == -math.huge then
            return "0"
        end
        return tostring(value)
    elseif t == "string" then
        local escaped = value:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', '\\n'):gsub('\r', '\\r'):gsub('\t', '\\t')
        return '"' .. escaped .. '"'
    elseif t == "table" then
        local isArray = true
        local n = 0
        for k, _ in pairs(value) do
            n = n + 1
            if type(k) ~= "number" then isArray = false; break end
        end
        if isArray and n > 0 then
            local parts = {}
            for i = 1, n do parts[i] = encode(value[i]) end
            return "[" .. table.concat(parts, ",") .. "]"
        else
            local parts = {}
            for k, v in pairs(value) do
                parts[#parts + 1] = encode(tostring(k)) .. ":" .. encode(v)
            end
            return "{" .. table.concat(parts, ",") .. "}"
        end
    end
    return "null"
end

local function skipWs(s, i)
    while i <= #s do
        local c = s:sub(i, i)
        if c ~= " " and c ~= "\t" and c ~= "\n" and c ~= "\r" then return i end
        i = i + 1
    end
    return i
end

local parseValue
local function parseString(s, i)
    local out, j = {}, i + 1
    while j <= #s do
        local c = s:sub(j, j)
        if c == '"' then return table.concat(out), j + 1 end
        if c == '\\' then
            local n = s:sub(j + 1, j + 1)
            if n == 'n' then out[#out + 1] = '\n'
            elseif n == 'r' then out[#out + 1] = '\r'
            elseif n == 't' then out[#out + 1] = '\t'
            else out[#out + 1] = n end
            j = j + 2
        else
            out[#out + 1] = c
            j = j + 1
        end
    end
    return table.concat(out), j
end

parseValue = function(s, i)
    i = skipWs(s, i)
    local c = s:sub(i, i)
    if c == '"' then
        return parseString(s, i)
    elseif c == '{' then
        local obj, j = {}, skipWs(s, i + 1)
        if s:sub(j, j) == '}' then return obj, j + 1 end
        while j <= #s do
            local k
            k, j = parseString(s, skipWs(s, j))
            j = skipWs(s, j) + 1 -- skip ':'
            local v
            v, j = parseValue(s, j)
            obj[k] = v
            j = skipWs(s, j)
            local nxt = s:sub(j, j)
            if nxt == ',' then j = j + 1
            elseif nxt == '}' then return obj, j + 1
            else return obj, j end
        end
        return obj, j
    elseif c == '[' then
        local arr, j = {}, skipWs(s, i + 1)
        if s:sub(j, j) == ']' then return arr, j + 1 end
        while j <= #s do
            local v
            v, j = parseValue(s, j)
            arr[#arr + 1] = v
            j = skipWs(s, j)
            local nxt = s:sub(j, j)
            if nxt == ',' then j = j + 1
            elseif nxt == ']' then return arr, j + 1
            else return arr, j end
        end
        return arr, j
    else
        -- number, true, false, null
        local j = i
        while j <= #s do
            local ch = s:sub(j, j)
            if ch == ',' or ch == '}' or ch == ']' or ch == ' '
                or ch == '\n' or ch == '\r' or ch == '\t' then break end
            j = j + 1
        end
        local token = s:sub(i, j - 1)
        if token == "true" then return true, j end
        if token == "false" then return false, j end
        if token == "null" then return nil, j end
        return tonumber(token), j
    end
end

local function decode(s)
    if not s or s == "" then return nil end
    local ok, value = pcall(function() return (parseValue(s, 1)) end)
    if not ok then return nil end
    return value
end

-- ------------------------------------------------------------------
-- File I/O via PZ's sandboxed writer (lands in Zomboid user folder).
-- ------------------------------------------------------------------

function Bridge.write(tbl)
    local w = getFileWriter(OUTGOING_FILE, true, false)
    if not w then return end
    w:write(encode(tbl))
    w:close()
end

function Bridge.read()
    local r = getFileReader(INCOMING_FILE, false)
    if not r then return nil end
    local chunks = {}
    while true do
        local line = r:readLine()
        if line == nil then break end
        chunks[#chunks + 1] = line
    end
    r:close()
    return decode(table.concat(chunks, "\n"))
end

return Bridge
