#!/usr/bin/env python3
"""Read-only command discovery for a Two Trees Bluer v3 (MKS WiFi module).

Usage:  python3 tools/discover.py <printer-ip> [port]

Sends a fixed allowlist of Marlin commands that only REPORT information
(position, endstops, settings, file list, print time, feed rate, ...). Nothing
here moves the printer, heats it, changes a setting or touches a print. The
script refuses to send anything that is not on the allowlist.

Turn off the Home Assistant integration while you run it: the printer module
seems to serve one client at a time. Paste the whole output when asking for help.
"""
import socket
import sys
import time

PORT = 8080

# Every entry is a pure query when sent with no parameters.
ALLOWED = (
    "M105",  # temperatures
    "M114",  # current position
    "M119",  # endstop states
    "M20",   # list files on the SD / storage
    "M31",   # print time so far
    "M211",  # soft endstop state (report only)
    "M220",  # feed rate percentage (report only)
    "M221",  # flow percentage (report only)
    "M503",  # settings report
    "M27",
    "M992",
    "M994",
)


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


def send(sock, cmd, wait=2.5):
    if cmd not in ALLOWED:
        raise SystemExit(f"Refusing to send {cmd!r}: not on the read-only allowlist")
    sock.sendall((cmd + "\r\n").encode())
    print(f">>> {cmd}")
    print(repr(read_for(sock, wait)))


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/discover.py <printer-ip> [port]")
        sys.exit(1)
    host = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else PORT
    try:
        sock = socket.create_connection((host, port), timeout=5)
    except OSError as err:
        print(f"Could not connect: {err}")
        sys.exit(2)
    with sock:
        print(f"Connected: {host}:{port}")
        read_for(sock, 1.0)
        for cmd in ALLOWED:
            send(sock, cmd, wait=4.0 if cmd in ("M503", "M20") else 2.5)


if __name__ == "__main__":
    main()
