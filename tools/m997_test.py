#!/usr/bin/env python3
"""Send M997 (printer state query on MKS firmware) once and print the reply.

Usage:  python3 tools/m997_test.py <printer-ip> [port]

Run with the printer idle. On MKS firmware M997 reports IDLE / PRINTING / PAUSE.
On plain Marlin M997 means "firmware update", so this is only sent once, only
after you agreed to it, and the script stops after the first reply. It sends
M105 before and after so you can see the printer is still answering normally.
Turn off the Home Assistant integration while it runs.
"""
import socket
import sys
import time

PORT = 8080
ALLOWED = ("M105", "M997")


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


def send(sock, cmd, wait):
    if cmd not in ALLOWED:
        raise SystemExit(f"Refusing to send {cmd!r}")
    sock.sendall((cmd + "\r\n").encode())
    print(f">>> {cmd}")
    reply = read_for(sock, wait)
    print(repr(reply))
    return reply


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/m997_test.py <printer-ip> [port]")
        sys.exit(1)
    host = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else PORT
    try:
        sock = socket.create_connection((host, port), timeout=5)
    except OSError as err:
        print(f"Could not connect: {err}")
        sys.exit(2)
    with sock:
        read_for(sock, 1.0)
        send(sock, "M105", 2.5)
        send(sock, "M997", 6.0)
        send(sock, "M105", 3.0)
    print("Done. If the second M105 answered normally the printer is fine.")


if __name__ == "__main__":
    main()
