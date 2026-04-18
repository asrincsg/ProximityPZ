"""
Proximity Voice Chat - Relay Server
===================================

Minimal UDP reflector. Clients REG themselves, then every voice packet
received is forwarded verbatim to all other known clients. Per-peer
spatial attenuation happens on the receiver (the companion app already
has its own in-game position to compare against).

The relay intentionally does not inspect payloads beyond a magic check:
it stays tiny and simple, and all decisions about who can hear what
live on the clients (where the PZ positions actually exist).
"""

from __future__ import annotations

import argparse
import socket
import time
from typing import Dict, Tuple


MAGIC = b"PZVC"
REG   = b"REG\x01"


def run(host: str, port: int) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    print(f"[relay] listening on {host}:{port}")

    clients: Dict[Tuple[str, int], Tuple[str, float]] = {}  # addr -> (name, last_seen)

    while True:
        try:
            data, addr = sock.recvfrom(4096)
        except KeyboardInterrupt:
            break

        now = time.time()

        if data.startswith(REG):
            ulen = data[4] if len(data) > 4 else 0
            name = data[5:5 + ulen].decode("utf-8", errors="replace")
            clients[addr] = (name, now)
            continue

        if not data.startswith(MAGIC):
            continue

        # Refresh sender liveness.
        if addr in clients:
            clients[addr] = (clients[addr][0], now)

        # Evict stale clients (no traffic for 30s).
        stale = [a for a, (_, t) in clients.items() if now - t > 30]
        for a in stale:
            clients.pop(a, None)

        # Broadcast to everyone else.
        for peer_addr in clients:
            if peer_addr == addr:
                continue
            try:
                sock.sendto(data, peer_addr)
            except OSError:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=48901)
    args = ap.parse_args()
    run(args.host, args.port)


if __name__ == "__main__":
    main()
