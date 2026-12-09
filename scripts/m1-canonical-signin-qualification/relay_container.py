"""Fixture-container relay: raw TLS bytes between stdio and one IPv4 loopback.

Run only via superviser's inspected owned test container/exec with no TTY.
A fixed 12-second/128-KiB budget applies per browser connection. No logs.
"""
from __future__ import annotations

import os
import select
import socket
from time import monotonic

PORT = 18467
MAX_BYTES = 131072


def pump() -> int:
    if os.environ.get("BASE2_M1_DISPOSABLE_CANONICAL_AUTH") != "1":
        return 2
    deadline = monotonic() + 12.0
    remaining_in = remaining_out = MAX_BYTES
    with socket.create_connection(("127.0.0.1", PORT), timeout=3) as peer:
        peer.settimeout(2)
        inputs: list[object] = [0, peer]
        while inputs:
            wait = deadline - monotonic()
            if wait <= 0:
                return 2
            ready, _, _ = select.select(inputs, [], [], wait)
            if not ready:
                return 2
            if 0 in ready:
                payload = os.read(0, min(16384, remaining_in + 1))
                remaining_in -= len(payload)
                if remaining_in < 0:
                    return 2
                if payload:
                    peer.sendall(payload)
                else:
                    inputs.remove(0)
                    peer.shutdown(socket.SHUT_WR)
            if peer in ready:
                payload = peer.recv(min(16384, remaining_out + 1))
                remaining_out -= len(payload)
                if remaining_out < 0:
                    return 2
                if not payload:
                    return 0
                view = memoryview(payload)
                while view:
                    left = deadline - monotonic()
                    if left <= 0 or not select.select([], [1], [], left)[1]:
                        return 2
                    n = os.write(1, view)
                    if n <= 0:
                        return 2
                    view = view[n:]
    return 0


if __name__ == "__main__":
    try:
        receipt = pump()
    except (OSError, ValueError):
        receipt = 2
    raise SystemExit(receipt)
