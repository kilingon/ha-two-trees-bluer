#!/usr/bin/env python3
"""Cancel test for a Two Trees Bluer v3 (MKS WiFi module).  THIS ENDS THE PRINT.

Usage:  python3 tools/cancel_test.py <printer-ip> [port]

Use a throwaway print (a few minutes in, something you do not mind losing).
Turn off the Home Assistant integration while it runs.

It checks that M997 says PRINTING or PAUSE (otherwise it sends nothing), asks
you to type CANCEL, sends M26 (stop print on MKS firmware) once, waits for M997
to say IDLE, then shows the heater targets. A cancelled print cannot be resumed.
If the heaters are still on afterwards it offers (type OFF) to send M104 S0 and
M140 S0. It never sends anything else.
"""
import re
import socket
import sys
import time

PORT = 8080
ALLOWED = ("M997", "M26", "M105", "M27", "M992", "M104 S0", "M140 S0")
TARGET_RE = re.compile(r"T:\s*[\d.]+\s*/\s*([\d.]+).*?B:\s*[\d.]+\s*/\s*([\d.]+)", re.S)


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
    reply = send(sock, "M997")
    for word in ("PRINTING", "PAUSE", "IDLE"):
        if f"M997 {word}" in reply:
            return word
    return None


def targets(sock):
    found = TARGET_RE.findall(send(sock, "M105"))
    return (float(found[-1][0]), float(found[-1][1])) if found else None


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/cancel_test.py <printer-ip> [port]")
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
        before = state(sock)
        print("State before:", before)
        if before not in ("PRINTING", "PAUSE"):
            print("No print is running. Nothing was sent.")
            sys.exit(3)
        print("\nThis will CANCEL the running print. It cannot be resumed.")
        if input("Type CANCEL to continue: ").strip() != "CANCEL":
            print("Not confirmed, nothing was sent.")
            sys.exit(4)
        send(sock, "M26")
        idle = False
        for _ in range(15):
            time.sleep(2)
            if state(sock) == "IDLE":
                idle = True
                break
        print("Stopped (M997 IDLE):", "YES" if idle else "NO")
        send(sock, "M27")
        send(sock, "M992")
        now = targets(sock)
        print("Heater targets (nozzle, bed):", now)
        if now and any(now):
            if input("Heaters are still on. Type OFF to send M104 S0 and M140 S0: ").strip() == "OFF":
                send(sock, "M104 S0")
                send(sock, "M140 S0")
                print("Targets now:", targets(sock))
    print("RESULT:", "cancel worked" if idle else "printer did not report IDLE, check the screen")


if __name__ == "__main__":
    main()
