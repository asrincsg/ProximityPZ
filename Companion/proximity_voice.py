"""
Proximity Voice Chat - Companion App
====================================

Runs alongside Project Zomboid. Handles everything PZ's Lua sandbox
cannot: microphone capture, voice activity detection, networked voice
transport, and distance-based spatial mixing.

Bridge (shared files in the Zomboid user folder):
    outgoing.json   PZ  -> companion  (player + peer positions, config)
    incoming.json   companion -> PZ   (mic amplitude + voice state)
    control.json    PZ  -> companion  (mute toggle from HUD)

Network:
    Voice packets are sent over UDP to a small relay server (see
    voice_server.py). Each packet is tagged with the sender's PZ
    username and 3D position so every receiver can attenuate it
    based on the receiver's own PZ position (read from outgoing.json).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np
import sounddevice as sd


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SAMPLE_RATE = 48000
FRAME_MS    = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 960 samples @ 48 kHz
CHANNELS_IN   = 1
CHANNELS_OUT  = 2  # stereo for left/right panning

# Default values — overridden per-frame by PZ sandbox vars.
DEFAULT_MAX_RANGE        = 18.0
DEFAULT_WHISPER_THRESH   = 0.15
DEFAULT_SHOUT_THRESH     = 0.65


def zomboid_user_dir() -> Path:
    """Return the folder PZ uses for user files (the same place Lua's
    getFileWriter writes to)."""
    if sys.platform.startswith("win"):
        return Path(os.path.expanduser("~")) / "Zomboid"
    return Path(os.path.expanduser("~")) / "Zomboid"


# ---------------------------------------------------------------------------
# Bridge (file-based IPC with PZ Lua)
# ---------------------------------------------------------------------------

@dataclass
class PeerPos:
    username: str
    x: float
    y: float
    z: float


@dataclass
class WorldState:
    local: Optional[PeerPos] = None
    peers: Dict[str, PeerPos] = field(default_factory=dict)
    max_range: float = DEFAULT_MAX_RANGE
    whisper_thresh: float = DEFAULT_WHISPER_THRESH
    shout_thresh: float = DEFAULT_SHOUT_THRESH
    muted: bool = False


class Bridge:
    def __init__(self, user_dir: Path):
        self.user_dir = user_dir
        self.out_file = user_dir / "ProximityVoiceChat_outgoing.json"
        self.in_file  = user_dir / "ProximityVoiceChat_incoming.json"
        self.ctl_file = user_dir / "ProximityVoiceChat_control.json"

    def read_world(self) -> WorldState:
        state = WorldState()
        try:
            data = json.loads(self.out_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return state

        lp = data.get("localPlayer")
        if lp:
            state.local = PeerPos(lp.get("username", ""),
                                  float(lp.get("x", 0)),
                                  float(lp.get("y", 0)),
                                  float(lp.get("z", 0)))
        for p in data.get("peers", []):
            u = p.get("username")
            if not u:
                continue
            state.peers[u] = PeerPos(u, float(p.get("x", 0)),
                                     float(p.get("y", 0)),
                                     float(p.get("z", 0)))
        cfg = data.get("config", {})
        state.max_range      = float(cfg.get("maxRange", DEFAULT_MAX_RANGE))
        state.whisper_thresh = float(cfg.get("whisperThreshold", DEFAULT_WHISPER_THRESH))
        state.shout_thresh   = float(cfg.get("shoutThreshold",  DEFAULT_SHOUT_THRESH))

        try:
            ctl = json.loads(self.ctl_file.read_text(encoding="utf-8"))
            state.muted = bool(ctl.get("muted", False))
        except (FileNotFoundError, json.JSONDecodeError):
            pass

        return state

    def write_mic_state(self, amplitude: float, state: str) -> None:
        tmp = self.in_file.with_suffix(".tmp")
        payload = {"amplitude": round(float(amplitude), 4), "state": state,
                   "ts": time.time()}
        try:
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(self.in_file)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Voice Activity Detection (simple RMS + thresholds from PZ)
# ---------------------------------------------------------------------------

def classify(amplitude: float, whisper: float, shout: float) -> str:
    if amplitude < whisper * 0.5:
        return "silent"
    if amplitude < whisper:
        return "whisper"
    if amplitude < shout:
        return "talk"
    return "shout"


# ---------------------------------------------------------------------------
# UDP transport
#
# Packet format (big-endian):
#     magic      4 bytes  "PZVC"
#     version    1 byte
#     user_len   1 byte
#     username   user_len bytes (utf-8)
#     x, y, z    3 x float32
#     samples    int16 PCM mono @ 48 kHz, 20 ms frame (960 samples)
# ---------------------------------------------------------------------------

MAGIC   = b"PZVC"
VERSION = 1


def pack_packet(username: str, pos: PeerPos, frame: np.ndarray) -> bytes:
    u = username.encode("utf-8")[:255]
    header = MAGIC + bytes([VERSION, len(u)]) + u
    header += struct.pack(">fff", pos.x, pos.y, pos.z)
    pcm = np.clip(frame, -1.0, 1.0)
    pcm_i16 = (pcm * 32767.0).astype("<i2").tobytes()
    return header + pcm_i16


def unpack_packet(data: bytes) -> Optional[Tuple[str, PeerPos, np.ndarray]]:
    if len(data) < 6 + 12 or data[:4] != MAGIC or data[4] != VERSION:
        return None
    ulen = data[5]
    off = 6
    if len(data) < off + ulen + 12:
        return None
    username = data[off:off + ulen].decode("utf-8", errors="replace")
    off += ulen
    x, y, z = struct.unpack(">fff", data[off:off + 12])
    off += 12
    pcm = np.frombuffer(data[off:], dtype="<i2").astype(np.float32) / 32767.0
    return username, PeerPos(username, x, y, z), pcm


# ---------------------------------------------------------------------------
# Spatial mixing
# ---------------------------------------------------------------------------

def distance_xy(a: PeerPos, b: PeerPos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def mix_into(out: np.ndarray, mono: np.ndarray,
             listener: PeerPos, source: PeerPos, max_range: float) -> None:
    """Mix `mono` into stereo `out` (shape: N,2) attenuated and panned
    relative to `listener`. Beyond max_range the source is inaudible."""
    dist = distance_xy(listener, source)
    if dist >= max_range:
        return

    # Smooth inverse-square-ish falloff, saturated near the listener.
    gain = max(0.0, 1.0 - (dist / max_range)) ** 2

    # Stereo pan from relative X offset. (PZ has no facing direction
    # surfaced here — using world-space dx gives a consistent cue.)
    dx = source.x - listener.x
    pan = max(-1.0, min(1.0, dx / max(1.0, max_range * 0.5)))
    left_gain  = gain * math.sqrt(0.5 * (1.0 - pan))
    right_gain = gain * math.sqrt(0.5 * (1.0 + pan))

    n = min(len(mono), len(out))
    out[:n, 0] += mono[:n] * left_gain
    out[:n, 1] += mono[:n] * right_gain


# ---------------------------------------------------------------------------
# Main app
# ---------------------------------------------------------------------------

class ProximityVoiceApp:
    def __init__(self, server_host: str, server_port: int,
                 username: Optional[str] = None):
        self.server_addr = (server_host, server_port)
        self.username = username or os.environ.get("USERNAME") or "player"
        self.bridge = Bridge(zomboid_user_dir())

        self.world = WorldState()
        self.world_lock = threading.Lock()

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.sock.bind(("0.0.0.0", 0))

        # Jitter buffer: per-sender deque of (pos, pcm).
        self.jitter: Dict[str, queue.Queue] = {}
        self.jitter_lock = threading.Lock()

        self.running = threading.Event()
        self.running.set()

    # ---- world-state polling -----------------------------------------
    def _poll_bridge(self):
        while self.running.is_set():
            ws = self.bridge.read_world()
            with self.world_lock:
                self.world = ws
            time.sleep(0.1)

    # ---- network receive ---------------------------------------------
    def _recv_loop(self):
        # Send a tiny registration packet so the relay learns our addr.
        self._register()
        last_reg = time.time()

        while self.running.is_set():
            if time.time() - last_reg > 5:
                self._register()
                last_reg = time.time()
            try:
                data, _ = self.sock.recvfrom(4096)
            except BlockingIOError:
                time.sleep(0.005)
                continue
            except OSError:
                break

            parsed = unpack_packet(data)
            if not parsed:
                continue
            sender, pos, pcm = parsed
            if sender == self.username:
                continue

            with self.jitter_lock:
                q = self.jitter.get(sender)
                if q is None:
                    q = queue.Queue(maxsize=10)
                    self.jitter[sender] = q
                if q.full():
                    try: q.get_nowait()
                    except queue.Empty: pass
                q.put_nowait((pos, pcm))

    def _register(self):
        # "REG\x01<user_len><user>" — the relay server uses this to add
        # us to the broadcast list.
        u = self.username.encode("utf-8")[:255]
        self.sock.sendto(b"REG\x01" + bytes([len(u)]) + u, self.server_addr)

    # ---- audio callbacks ---------------------------------------------
    def _input_cb(self, indata, frames, time_info, status):
        mono = indata[:, 0].astype(np.float32, copy=False)
        rms = float(np.sqrt(np.mean(mono * mono))) if len(mono) else 0.0
        amp = min(1.0, rms * 3.0)  # cheap headroom compensation

        with self.world_lock:
            ws = self.world
            local = ws.local
            muted = ws.muted
            whisper = ws.whisper_thresh
            shout = ws.shout_thresh

        state = "silent" if muted else classify(amp, whisper, shout)
        self.bridge.write_mic_state(0.0 if muted else amp, state)

        if muted or state == "silent" or local is None:
            return

        packet = pack_packet(self.username, local, mono)
        try:
            self.sock.sendto(packet, self.server_addr)
        except OSError:
            pass

    def _output_cb(self, outdata, frames, time_info, status):
        outdata.fill(0.0)
        with self.world_lock:
            ws = self.world
            local = ws.local
            max_range = ws.max_range

        if local is None:
            return

        mix = np.zeros((frames, 2), dtype=np.float32)
        with self.jitter_lock:
            senders = list(self.jitter.items())

        for sender, q in senders:
            try:
                pos, pcm = q.get_nowait()
            except queue.Empty:
                continue
            peer = ws.peers.get(sender, pos)  # prefer PZ's known pos
            mix_into(mix, pcm, local, peer, max_range)

        np.clip(mix, -1.0, 1.0, out=mix)
        outdata[:] = mix

    # ---- run ----------------------------------------------------------
    def run(self):
        t1 = threading.Thread(target=self._poll_bridge, daemon=True)
        t2 = threading.Thread(target=self._recv_loop,   daemon=True)
        t1.start(); t2.start()

        stream_in = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=CHANNELS_IN,
            blocksize=FRAME_SAMPLES, dtype="float32",
            callback=self._input_cb)
        stream_out = sd.OutputStream(
            samplerate=SAMPLE_RATE, channels=CHANNELS_OUT,
            blocksize=FRAME_SAMPLES, dtype="float32",
            callback=self._output_cb)

        print(f"[pvc] user={self.username} server={self.server_addr}")
        print(f"[pvc] bridge dir: {self.bridge.user_dir}")

        with stream_in, stream_out:
            try:
                while self.running.is_set():
                    time.sleep(0.25)
            except KeyboardInterrupt:
                pass
        self.running.clear()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="127.0.0.1",
                    help="Voice relay host")
    ap.add_argument("--port", type=int, default=48901,
                    help="Voice relay UDP port")
    ap.add_argument("--username", default=None,
                    help="PZ username (must match in-game)")
    args = ap.parse_args()

    app = ProximityVoiceApp(args.server, args.port, args.username)
    app.run()


if __name__ == "__main__":
    main()
