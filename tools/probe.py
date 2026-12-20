#!/usr/bin/env python3
"""Read-only probe for a Two Trees Bluer v3 (MKS WiFi module).

Usage:  python3 tools/probe.py <printer-ip> [port]

Sends only query commands (firmware, temperatures, print status) and prints the
raw replies. It never sends motion, heating or any state-changing command.
Attach its output when reporting a problem.
"""
import socket
import sys
import time

PORT = 8080
COMMANDS = ["M115", "M105", "M27", "M992", "M994"]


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


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/probe.py <printer-ip> [port]")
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
        print("--- data received on connect ---")
        print(repr(read_for(sock, 1.5)))
        for cmd in COMMANDS:
            sock.sendall((cmd + "\r\n").encode())
            print(f">>> {cmd}")
            print(repr(read_for(sock, 2.0)))


if __name__ == "__main__":
    main()
