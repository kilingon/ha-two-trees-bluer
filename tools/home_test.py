#!/usr/bin/env python3
"""Homing test for a Two Trees Bluer v3 (MKS WiFi module).  THE PRINTER MOVES.

Usage:  python3 tools/home_test.py <printer-ip> [port]

Before you run it: no print running, nothing on the bed or in the way of the
head, hands clear. Stay next to the printer with the power switch in reach.
Turn off the Home Assistant integration while it runs.

The printer does not send back its position, so this script cannot tell whether
the move worked: you watch the printer and report what you saw.

It checks that M997 says IDLE (otherwise it sends nothing), asks you to type
HOME, sends G28 (home all axes) once and waits up to 90 s, checking that M997
stays IDLE and M105 still answers. Then it asks you to type MOTORS to send M84
(release the stepper motors, so the head can be moved by hand). It sends nothing
else.
"""
import socket
import sys
import time

PORT = 8080
ALLOWED = ("M997", "M105", "G28", "M84")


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


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 tools/home_test.py <printer-ip> [port]")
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
        first = state(sock)
        print("State before:", first)
        if first != "IDLE":
            print("The printer is not reporting IDLE. Nothing was sent.")
            sys.exit(3)
        print("\nThe printer will HOME all axes: the head and bed move.")
        if input("Is the bed clear and are you next to the printer? Type HOME: ").strip() != "HOME":
            print("Not confirmed, nothing was sent.")
            sys.exit(4)
        send(sock, "G28", 2.0)
        start = time.time()
        while time.time() - start < 90:
            time.sleep(5)
            print(f"  [{int(time.time() - start)} s] state: {state(sock)}")
            send(sock, "M105", 2.0)
            if input("  Finished moving? Press Enter to keep checking, or type y: ").strip().lower() == "y":
                break
        print("\nDid the printer home (X, Y and Z)? Note what you saw.")
        if input("Type MOTORS to release the stepper motors (M84), anything else to skip: ").strip() == "MOTORS":
            send(sock, "M84", 2.0)
            print("Motors released: try moving the head by hand (the bed/Z may drop slightly).")
        print("Final state:", state(sock))
    print("Done. Tell me what you saw: did it home, in what order, any noise or problem?")


if __name__ == "__main__":
    main()
