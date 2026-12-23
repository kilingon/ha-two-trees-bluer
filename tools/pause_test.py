#!/usr/bin/env python3
"""Pause and resume test for a Two Trees Bluer v3 (MKS WiFi module).

Usage:  python3 tools/pause_test.py <printer-ip> [hold-seconds] [port]

1. Start a print yourself from the printer's screen and let it run for a few
   minutes (not the first layer), so the nozzle is hot and the print is stable.
2. Run this script with the Home Assistant integration turned off.

It checks that M997 says PRINTING (otherwise it sends nothing), asks you to
type PAUSE to continue, sends M25, waits for M997 to say PAUSE, holds the pause
for hold-seconds (default 20) and sends M24 to resume, then checks that M997
says PRINTING again. It never sends M26 (cancel) or any other command. If the
resume does not work it tells you to press resume on the printer screen.
"""
import socket
import sys
import time

PORT = 8080
ALLOWED = ("M997", "M25", "M24")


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


def send(sock, cmd, wait=3.0):
    if cmd not in ALLOWED:
        raise SystemExit(f"Refusing to send {cmd!r}")
    sock.sendall((cmd + "\r\n").encode())
    reply = read_for(sock, wait)
    print(f">>> {cmd}\n    {reply!r}")
    return reply


def state(sock):
    reply = send(sock, "M997", 3.0)
    for word in ("PRINTING", "PAUSE", "IDLE"):
        if f"M997 {word}" in reply:
            return word
    return None


def wait_for(sock, wanted, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if state(sock) == wanted:
            return True
        time.sleep(2)
    return False


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/pause_test.py <printer-ip> [hold-seconds] [port]")
        sys.exit(1)
    host = sys.argv[1]
    hold = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    port = int(sys.argv[3]) if len(sys.argv) > 3 else PORT
    hold = max(5, min(hold, 120))
    try:
        sock = socket.create_connection((host, port), timeout=5)
    except OSError as err:
        print(f"Could not connect: {err}")
        sys.exit(2)
    with sock:
        read_for(sock, 1.0)
        first = state(sock)
        print("State before:", first)
        if first != "PRINTING":
            print("The printer is not reporting PRINTING. Nothing was sent.")
            sys.exit(3)
        if input("Type PAUSE to pause the running print: ").strip() != "PAUSE":
            print("Cancelled, nothing was sent.")
            sys.exit(4)
        send(sock, "M25")
        paused = wait_for(sock, "PAUSE")
        print("Paused:", "YES" if paused else "NO (no PAUSE reported)")
        print(f"Holding for {hold} s ...")
        time.sleep(hold)
        send(sock, "M24")
        resumed = wait_for(sock, "PRINTING")
        print("Resumed:", "YES" if resumed else "NO")
        if not resumed:
            print("!! Press resume on the printer screen to continue the print.")
    print("RESULT:", "pause and resume both worked" if paused and resumed else "check the output above")


if __name__ == "__main__":
    main()
