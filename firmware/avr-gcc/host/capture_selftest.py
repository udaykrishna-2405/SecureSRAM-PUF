#!/usr/bin/env python3
"""
capture_selftest.py — SecureSRAM-PUF Phase 1 host script.
Pairs with firmware/uno_selftest/uno_puf.c (Uno as stand-in DUT, manual USB power cycling).

Usage:  python3 capture_selftest.py --port /dev/ttyUSB0 --count 30 --min-off 10
Needs:  pip install pyserial   |   10 uF capacitor RESET->GND on the Uno
"""
import argparse
import sqlite3
import struct
import time

import serial
from serial.tools import list_ports

MAGIC = b"\xA5\x5A\xC3\x3C"
SRAM_LEN = 2048
FRAME_LEN = 4 + 3 + SRAM_LEN + 4          # magic | idx rst_bl mcusr | sram | temp sum
PORF, EXTRF, BORF, WDRF = 0x01, 0x02, 0x04, 0x08
BAUD = 250000

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (
    id           INTEGER PRIMARY KEY,
    ts           REAL    NOT NULL,
    device       TEXT    NOT NULL,
    off_s        REAL,
    read_idx     INTEGER,
    rst_bl       INTEGER,
    mcusr        INTEGER,
    temp_raw     INTEGER,
    csum_ok      INTEGER,
    reread_match INTEGER,
    valid        INTEGER,
    sram         BLOB    NOT NULL
);
"""


def present(port):
    return any(p.device == port for p in list_ports.comports())


def wait_until(port, want, poll=0.05):
    while present(port) != want:
        time.sleep(poll)
    return time.time()


def open_port(port, tries=40):
    for _ in range(tries):
        try:
            s = serial.Serial()
            s.port, s.baudrate, s.timeout = port, BAUD, 0.1
            s.dtr = s.rts = False            # the RESET capacitor is the real protection
            s.open()
            time.sleep(2)                    # allow firmware to finish booting
            return s
        except (serial.SerialException, OSError):
            time.sleep(0.1)                  # udev may still be setting permissions
    raise RuntimeError(f"could not open {port}")


def read_frame(ser, timeout=2.0):
    ser.reset_input_buffer()
    ser.write(b"D")
    buf, end = b"", time.time() + timeout
    while time.time() < end:
        buf += ser.read(max(1, ser.in_waiting))
        i = buf.find(MAGIC)
        if i >= 0 and len(buf) - i >= FRAME_LEN:
            return buf[i:i + FRAME_LEN]
    return None


def parse(f):
    sram = f[7:7 + SRAM_LEN]
    temp, csum = struct.unpack_from("<HH", f, 7 + SRAM_LEN)
    return {
        "read_idx": f[4], "rst_bl": f[5], "mcusr": f[6],
        "sram": sram, "temp_raw": temp,
        "csum_ok": (sum(sram) & 0xFFFF) == csum,
    }


def popcount(b):
    return bin(int.from_bytes(b, "little")).count("1")


def fhd(a, b):
    return popcount(bytes(x ^ y for x, y in zip(a, b))) / (8 * len(a))


def is_valid(c, off_s, min_off):
    flags = c["rst_bl"] | c["mcusr"]
    return bool(c["csum_ok"] and off_s >= min_off
                and flags & PORF and not flags & (EXTRF | WDRF))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="/dev/ttyUSB0", help="CH340 clones: /dev/ttyUSB0, 16U2: /dev/ttyACM0")
    ap.add_argument("--count", type=int, default=10, help="number of VALID captures")
    ap.add_argument("--min-off", type=float, default=10.0, help="min unplugged time (s)")
    ap.add_argument("--device", default="PIPELINE-TEST")
    ap.add_argument("--db", default="sram_puf_selftest.db")
    a = ap.parse_args()

    db = sqlite3.connect(a.db)
    db.executescript(SCHEMA)
    row = db.execute("SELECT sram FROM captures WHERE device=? AND valid=1 "
                     "ORDER BY id LIMIT 1", (a.device,)).fetchone()
    ref = row[0] if row else None

    if present(a.port):
        print("Unplug the Uno to start.")
        t_off = wait_until(a.port, False)
    else:
        t_off = time.time()                  # lower bound on off-time

    n = 0
    while n < a.count:
        print(f"[{n + 1}/{a.count}] Plug the Uno in (min off-time {a.min_off:.0f} s)...")
        t_on = wait_until(a.port, True)
        off_s = t_on - t_off

        ser = open_port(a.port)
        f1 = read_frame(ser)
        f2 = read_frame(ser)                 # re-read: link-integrity check
        ser.close()

        if not f1:
            print("  ! no frame (check RESET cap, firmware, baud, ModemManager)")
        else:
            c = parse(f1)
            reread = f2 is not None and parse(f2)["sram"] == c["sram"]
            valid = is_valid(c, off_s, a.min_off)
            db.execute(
                "INSERT INTO captures (ts, device, off_s, read_idx, rst_bl, mcusr, "
                "temp_raw, csum_ok, reread_match, valid, sram) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (t_on, a.device, off_s, c["read_idx"], c["rst_bl"], c["mcusr"],
                 c["temp_raw"], int(c["csum_ok"]), int(reread), int(valid), c["sram"]))
            db.commit()

            flags = c["rst_bl"] | c["mcusr"]
            hw = popcount(c["sram"]) / (8 * SRAM_LEN)
            msg = (f"  off={off_s:5.1f}s flags=0x{flags:02X} temp={c['temp_raw']} "
                   f"HW={hw:.4f} csum={'ok' if c['csum_ok'] else 'BAD'} "
                   f"reread={'ok' if reread else 'MISMATCH'}")
            if valid:
                if ref is None:
                    ref = c["sram"]
                    msg += " ref=this"
                else:
                    msg += f" FHD_ref={fhd(ref, c['sram']):.4f}"
                n += 1
            print(msg + ("  VALID" if valid else "  REJECTED"))
            if flags == 0:
                print("  ! reset flags are 0: bootloader may not pass them; report this")

        print("  Unplug the Uno.")
        t_off = wait_until(a.port, False)

    print("Done.")


if __name__ == "__main__":
    main()
