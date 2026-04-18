--[[
    ProximityVoiceChat_UI
    --------------------------------------------------------------------
    Minimal HUD: an icon in the top-right corner that lights up based on
    the voice state reported by the companion app (silent / whisper /
    talk / shout). Clicking it toggles local mic mute by writing a
    control flag that the companion watches.
--]]

require "ProximityVoiceChat_Bridge"

local Bridge = ProximityVoiceChat.Bridge

local HUD = ISPanel:derive("ProximityVoiceChatHUD")

local COLORS = {
    silent  = { r = 0.3, g = 0.3, b = 0.3 },
    whisper = { r = 0.2, g = 0.6, b = 0.9 },
    talk    = { r = 0.2, g = 0.9, b = 0.2 },
    shout   = { r = 0.9, g = 0.3, b = 0.2 },
}

function HUD:initialise()
    ISPanel.initialise(self)
    self.state = "silent"
    self.muted = false
end

function HUD:prerender()
    ISPanel.prerender(self)
    local c = COLORS[self.state] or COLORS.silent
    if self.muted then c = { r = 0.15, g = 0.15, b = 0.15 } end
    self:drawRect(0, 0, self.width, self.height, 0.85, c.r, c.g, c.b)
    self:drawRectBorder(0, 0, self.width, self.height, 1, 0, 0, 0)

    local label
    if self.muted then label = "MUTE"
    else label = self.state:upper() end
    self:drawText(label, 6, 4, 1, 1, 1, 1, UIFont.Small)
end

function HUD:onMouseUp(x, y)
    self.muted = not self.muted
    -- Drop a tiny control flag the companion polls.
    local w = getFileWriter("ProximityVoiceChat_control.json", true, false)
    if w then
        w:write(self.muted and '{"muted":true}' or '{"muted":false}')
        w:close()
    end
end

function HUD:updateFromBridge()
    local incoming = Bridge.read()
    if incoming and incoming.state then
        self.state = incoming.state
    end
end

local hud
local function onGameStart()
    if hud then return end
    hud = HUD:new(getCore():getScreenWidth() - 90, 10, 78, 24)
    hud:initialise()
    hud:addToUIManager()
    Events.OnTick.Add(function()
        if hud then hud:updateFromBridge() end
    end)
end

Events.OnGameStart.Add(onGameStart)
