#!/usr/bin/env python3
"""Smallest possible control test for a Two Trees Bluer v3 (MKS WiFi module).

Usage:  python3 tools/heat_test.py <printer-ip> [port]

Run it with the printer idle and nothing printing. It only touches the heater
targets, and never raises them above 40 C:

  1. M140 S0 / M104 S0   (targets are already 0, nothing changes)
  2. M140 S30            (bed target 30 C, harmless)
  3. M104 S40            (nozzle target 40 C, harmless)
  4. back to 0 for both heaters

After each step it reads M105 and shows whether the target followed. Whatever
happens, it finishes by sending M140 S0 and M104 S0 so nothing stays heated.
Turn off the Home Assistant integration while it runs.
"""
import re
import socket
import sys
import time

PORT = 8080
# The only state-changing commands this script may ever send.
ALLOWED = ("M140 S0", "M104 S0", "M140 S30", "M104 S40", "M105")
TEMP_RE = re.compile(r"B:\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)")
NOZZLE_RE = re.compile(r"T:\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)")


def read_for(sock, seconds):
    sock.settimeout(0.3)
    end = time.time() + seconds
    buf = b""
    while time.time() < end:
        try:
            data = sock.recv(4096)
            if not data:
                break
            buf += data
        except socket.timeout:
            continue
    return buf.decode(errors="replace")


def send(sock, cmd, wait=2.0):
    if cmd not in ALLOWED:
        raise SystemExit(f"Refusing to send {cmd!r}")
    sock.sendall((cmd + "\r\n").encode())
    return read_for(sock, wait)


def targets(sock):
    """Return (nozzle_target, bed_target) from the newest M105 reply, or None."""
    reply = send(sock, "M105", 2.5)
    bed = TEMP_RE.findall(reply)
    nozzle = NOZZLE_RE.findall(reply)
    if not bed or not nozzle:
        return None
    return float(nozzle[-1][1]), float(bed[-1][1])


def step(sock, cmd, expect, index=1):
    print(f">>> {cmd}")
    print("   reply:", repr(send(sock, cmd)))
    time.sleep(1.0)
    now = targets(sock)
    ok = now is not None and now[index] == expect
    print(f"   M105 targets (nozzle, bed): {now}  ->",
          "OK" if ok else f"target is not {expect}")
    return ok


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/heat_test.py <printer-ip> [port]")
        sys.exit(1)
    host = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else PORT
    try:
        sock = socket.create_connection((host, port), timeout=5)
    except OSError as err:
        print(f"Could not connect: {err}")
        sys.exit(2)
    results = []
    with sock:
        read_for(sock, 1.0)
        start = targets(sock)
        print("Start targets (nozzle, bed):", start)
        if start is None or start != (0.0, 0.0):
            print("Targets are not 0/0 or unreadable: a print or heating may be "
                  "active. Stopping without sending anything.")
            sys.exit(3)
        try:
            print(">>> M104 S0")
            print("   reply:", repr(send(sock, "M104 S0")))
            results.append(step(sock, "M140 S0", 0.0))
            results.append(step(sock, "M140 S30", 30.0))
            results.append(step(sock, "M104 S40", 40.0, index=0))
        finally:
            print("--- cleanup: back to 0 ---")
            send(sock, "M140 S0")
            send(sock, "M104 S0")
            print("Final targets (nozzle, bed):", targets(sock))
    print("RESULT:", "all steps OK" if results and all(results) else "check the output above")


if __name__ == "__main__":
    main()
