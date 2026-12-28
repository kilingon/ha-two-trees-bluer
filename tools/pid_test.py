#!/usr/bin/env python3
"""PID auto-tune probe for a Two Trees Bluer v3 (MKS WiFi module).  IT HEATS.

Usage:  python3 tools/pid_test.py <printer-ip> nozzle|bed [target] [cycles] [port]

  nozzle: target 150-250 C (default 200), bed: target 40-100 C (default 60)
  cycles: 3-8 (default 5). More cycles = longer but more accurate.

Stay next to the printer. The heater stays on for several minutes and the fan
cycles. Keep the power switch in reach. Turn off the Home Assistant integration
while it runs. Nothing may be on the bed.

This sends M303 WITHOUT the U1 flag and never M500, so it does not change any
printer setting. It only watches what the printer sends back, to find out
whether the Kp/Ki/Kd result is visible over this connection at all.

It checks that M997 says IDLE (otherwise it sends nothing), asks you to type
PID, sends M303 once, then prints everything the printer sends (timestamped,
temperature noise shortened) for up to 15 minutes. Press Ctrl-C to stop watching;
the script then sends M104 S0 and M140 S0. If the heater does not switch off,
turn the printer off with its power switch.
"""
import re
import socket
import sys
import time

PORT = 8080
LIMITS = {"nozzle": (150, 250, 200, 0), "bed": (40, 100, 60, -1)}
WATCH_SECONDS = 15 * 60
TEMP_LINE = re.compile(r"^(T0?:|WIFI:)")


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
    allowed = cmd in ("M997", "M105", "M104 S0", "M140 S0") or re.fullmatch(
        r"M303 E(0|-1) S\d{2,3} C[3-8]", cmd
    )
    if not allowed:
        raise SystemExit(f"Refusing to send {cmd!r}")
    sock.sendall((cmd + "\r\n").encode())
    return read_for(sock, wait)


def main():
    args = sys.argv[1:]
    if len(args) < 2 or args[1] not in LIMITS:
        print(__doc__)
        sys.exit(1)
    host, heater = args[0], args[1]
    low, high, default, index = LIMITS[heater]
    target = int(args[2]) if len(args) > 2 else default
    cycles = int(args[3]) if len(args) > 3 else 5
    port = int(args[4]) if len(args) > 4 else PORT
    if not low <= target <= high or not 3 <= cycles <= 8:
        print(f"Target must be {low}-{high} and cycles 3-8.")
        sys.exit(1)
    try:
        sock = socket.create_connection((host, port), timeout=5)
    except OSError as err:
        print(f"Could not connect: {err}")
        sys.exit(2)
    with sock:
        read_for(sock, 1.0)
        reply = send(sock, "M997")
        print("M997:", repr(reply))
        if "M997 IDLE" not in reply:
            print("The printer is not reporting IDLE. Nothing was sent.")
            sys.exit(3)
        print(f"\nThis will heat the {heater} to {target} C and cycle it {cycles} times "
              "(several minutes).")
        if input("Nothing on the bed and you are next to the printer? Type PID: ").strip() != "PID":
            print("Not confirmed, nothing was sent.")
            sys.exit(4)
        cmd = f"M303 E{index} S{target} C{cycles}"
        print(f">>> {cmd}")
        start = time.time()
        sock.sendall((cmd + "\r\n").encode())
        try:
            while time.time() - start < WATCH_SECONDS:
                text = read_for(sock, 5.0)
                for line in text.replace("\r", "\n").split("\n"):
                    line = line.strip()
                    if not line:
                        continue
                    stamp = f"[{int(time.time() - start):4d}s]"
                    print(stamp, line[:60] + ("..." if TEMP_LINE.match(line) and len(line) > 60 else "")
                          if TEMP_LINE.match(line) else f"{stamp} >>> {line}")
        except KeyboardInterrupt:
            print("\nStopped watching.")
        finally:
            print("--- switching heaters off ---")
            for off in ("M104 S0", "M140 S0"):
                send(sock, off, 2.0)
            print("M105:", repr(send(sock, "M105", 3.0)))
    print("Done. Paste the lines marked '>>>' and the last M105 reply.")


if __name__ == "__main__":
    main()
