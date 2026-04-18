# Proximity Voice Chat — Project Zomboid

A mod + companion app that adds real microphone-driven proximity voice chat
to Project Zomboid.

- **Nearby allies only** can hear you; voice fades with distance and pans
  left/right in stereo.
- **Zombies and the environment react** to your real voice — the louder you
  talk, the bigger the in-game sound radius. Whispering keeps you hidden;
  shouting brings the horde.
- **Sandbox tuning** for max hearing range, whisper/shout thresholds, and
  whether voice should attract zombies at all.

## Why two pieces?

Project Zomboid's Lua sandbox cannot capture audio or open sockets. So the
project is split in two:

| Piece | Lives in | Job |
|---|---|---|
| **Mod** (Lua) | `Contents/mods/ProximityVoiceChat/` | Reads PZ world state, writes player positions, triggers in-game sound events that zombies react to |
| **Companion** (Python) | `Companion/` | Captures mic, runs voice-activity detection, streams voice to other players over UDP, spatialises incoming voice based on PZ positions |

The two talk through small JSON files in the `Zomboid/` user folder
(the same place PZ's `getFileWriter` writes to).

```
PZ Lua  --outgoing.json--> Companion  (local player + peers + config)
PZ Lua  <--incoming.json-- Companion  (mic amplitude + voice state)
PZ Lua  --control.json---> Companion  (mute toggle from HUD)
```

## Install

### 1. The mod
Copy `Contents/mods/ProximityVoiceChat/` into your PZ mods folder:

- Windows: `%USERPROFILE%\Zomboid\mods\`
- Linux / macOS: `~/Zomboid/mods/`

Enable **Proximity Voice Chat** in the in-game Mods menu. On a dedicated
server, add `ProximityVoiceChat` to `Mods=` and `WorkshopItems=` (if
published) in `servertest.ini`.

### 2. The companion

```bash
cd Companion
pip install -r requirements.txt
```

### 3. The relay server (one per game session)

Anyone can host it (the server host, or the PZ dedicated server box):

```bash
python voice_server.py --port 48901
```

Open UDP port 48901 (or whatever you choose) on that machine.

## Run

Each player starts the companion before or after joining the game:

```bash
python proximity_voice.py --server <relay-ip> --port 48901 --username YourPZName
```

`--username` must match your in-game PZ username exactly — that's how the
companion matches incoming voice packets to the correct in-game position
for spatial mixing.

## Sandbox options

Configured in the host's world settings (Sandbox → Proximity Voice Chat):

| Option | Default | Effect |
|---|---|---|
| `MaxHearingRange` | 18 tiles | Max distance allies can hear you and zombies react |
| `NoiseMultiplier` | 1.0 | Global multiplier on generated sound radius |
| `VoiceAttractsZombies` | true | Turn off for PvE-friendly voice only |
| `WhisperThreshold` | 0.15 | Below this RMS, you're whispering — tiny footprint |
| `ShoutThreshold` | 0.65 | Above this RMS, you're shouting — big footprint |
| `UpdateIntervalTicks` | 5 | Ticks between bridge file updates (lower = snappier) |

## How the "zombies hear you" part works

Each tick, the companion writes a voice state (`silent` / `whisper` / `talk`
/ `shout`) based on your mic RMS. The Lua client reads it and calls
`WorldSoundManager:addSound` at the player's position with a radius that
scales with the state. That's the same API the game uses for gunshots
and smashing windows — zombies investigate normally.

## How "only nearby allies can hear you" works

Voice is sent over UDP to the relay, which broadcasts to every connected
client. Each receiver already knows its *own* PZ position (from its own
`outgoing.json`) and the sender's PZ position (embedded in the packet).
Distance → gain; X offset → stereo pan. Beyond `MaxHearingRange`, gain is
zero and the packet is silently dropped during mixing.

Nothing about hearing is server-authoritative, which keeps the relay tiny
— but it also means voice isn't spoof-proof. For a public server, put the
relay behind the same auth your PZ server uses, or restrict it by IP.

## Troubleshooting

- **No one hears me.** Confirm `--username` matches in-game. Confirm the
  relay is reachable (`nc -u <relay-ip> 48901`). Check the HUD isn't
  showing `MUTE`.
- **Zombies ignore me.** Check `VoiceAttractsZombies` is on and
  `NoiseMultiplier` > 0. Shout into the mic to test — the HUD should flash
  red.
- **Voice is choppy.** Lower `UpdateIntervalTicks` to 2 for faster position
  updates. Check CPU use on the relay box.
- **I can hear myself.** The companion drops packets where sender ==
  local username — mismatched usernames will cause self-echo.

## File layout

```
ProximityZomboid/
├── README.md
├── Contents/
│   └── mods/
│       └── ProximityVoiceChat/
│           ├── mod.info
│           └── media/lua/
│               ├── client/
│               │   ├── ProximityVoiceChat_Bridge.lua
│               │   ├── ProximityVoiceChat_Client.lua
│               │   └── ProximityVoiceChat_UI.lua
│               ├── server/
│               │   └── ProximityVoiceChat_Server.lua
│               └── shared/Sandbox/
│                   └── ProximityVoiceChat_SandboxVars.txt
└── Companion/
    ├── proximity_voice.py      # per-player: mic + mixing
    ├── voice_server.py         # one per game: UDP relay
    └── requirements.txt
```
