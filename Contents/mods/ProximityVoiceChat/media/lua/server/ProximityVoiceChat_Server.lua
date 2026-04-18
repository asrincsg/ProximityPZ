--[[
    ProximityVoiceChat_Server
    --------------------------------------------------------------------
    Relays the UDP voice-server endpoint (configured server-side) to
    every connecting client so the companion app knows where to stream
    voice packets. Using a server-known endpoint avoids each player
    having to type IPs by hand.
--]]

local function onClientCommand(module, command, player, args)
    if module ~= "ProximityVoiceChat" then return end

    if command == "requestVoiceServer" then
        local endpoint = getServerOptions():getOption("ProximityVoiceServer")
        if not endpoint or endpoint == "" then
            endpoint = "127.0.0.1:48901"
        end
        sendServerCommand(player, "ProximityVoiceChat", "voiceServer", {
            endpoint = endpoint,
        })
    end
end

Events.OnClientCommand.Add(onClientCommand)
