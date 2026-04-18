--[[
    ProximityVoiceChat_Client
    --------------------------------------------------------------------
    Runs on every client. Each tick:
      1. Publishes local player + nearby online players to the bridge,
         so the companion app can spatialise each voice stream.
      2. Reads back the companion's mic-amplitude / voice-state, and
         emits an in-game sound so zombies and NPCs react to the
         player's real voice (louder talk = larger sound radius).
--]]

require "ProximityVoiceChat_Bridge"

local Bridge  = ProximityVoiceChat.Bridge
local Options = nil -- cached SandboxVars.ProximityVoiceChat

local tickCounter = 0
local lastSoundState = "silent"
local lastSoundTick = 0

local function getOptions()
    if Options then return Options end
    if SandboxVars and SandboxVars.ProximityVoiceChat then
        Options = SandboxVars.ProximityVoiceChat
    end
    return Options
end

local function collectPeers(player)
    local peers = {}
    local onlinePlayers = getOnlinePlayers()
    if not onlinePlayers then return peers end
    for i = 0, onlinePlayers:size() - 1 do
        local other = onlinePlayers:get(i)
        if other and other ~= player then
            peers[#peers + 1] = {
                username = other:getUsername(),
                x = other:getX(),
                y = other:getY(),
                z = other:getZ(),
            }
        end
    end
    return peers
end

--- Emit an in-game sound at the player's position so zombies hear them.
-- Radius scales with the mic amplitude state reported by the companion.
local function emitVoiceSound(player, state, amplitude)
    local opts = getOptions()
    if not opts or not opts.VoiceAttractsZombies then return end

    local baseRange = opts.MaxHearingRange or 18
    local mult      = opts.NoiseMultiplier or 1.0
    local radius

    if state == "silent" then
        return
    elseif state == "whisper" then
        radius = baseRange * 0.25
    elseif state == "talk" then
        radius = baseRange * 0.65
    elseif state == "shout" then
        radius = baseRange * 1.5
    else
        radius = baseRange * (amplitude or 0.5)
    end

    radius = math.floor(radius * mult + 0.5)
    if radius < 1 then return end

    -- WorldSoundManager: addSound(source, x, y, z, radius, volume)
    local wsm = getWorld():getWorldSoundManager()
    if wsm then
        wsm:addSound(player, player:getX(), player:getY(), player:getZ(),
                     radius, radius)
    end
end

local function onTick()
    local player = getSpecificPlayer(0)
    if not player then return end

    local opts = getOptions()
    local interval = (opts and opts.UpdateIntervalTicks) or 5
    tickCounter = tickCounter + 1
    if tickCounter < interval then return end
    tickCounter = 0

    -- --- Lua -> Companion -----------------------------------------
    Bridge.write({
        schema = 1,
        localPlayer = {
            username = player:getUsername(),
            x = player:getX(),
            y = player:getY(),
            z = player:getZ(),
        },
        peers  = collectPeers(player),
        config = {
            maxRange         = opts and opts.MaxHearingRange       or 18,
            whisperThreshold = opts and opts.WhisperThreshold      or 0.15,
            shoutThreshold   = opts and opts.ShoutThreshold        or 0.65,
        },
    })

    -- --- Companion -> Lua -----------------------------------------
    local incoming = Bridge.read()
    if not incoming then return end

    local state = incoming.state or "silent"
    local amp   = tonumber(incoming.amplitude) or 0

    -- Throttle sound emission so we don't spawn 60/sec.
    local now = getGameTime():getWorldAgeHours() * 3600
    if state ~= "silent" and (now - lastSoundTick) > 0.5 then
        emitVoiceSound(player, state, amp)
        lastSoundTick = now
    end
    lastSoundState = state
end

local function onGameStart()
    Events.OnTick.Add(onTick)
end

Events.OnGameStart.Add(onGameStart)
