"""Serial capture from the SRAM-dump firmware.

Protocol (fixed): host sends b"D"; device answers
b"SRAM" + 2048 raw SRAM bytes + b"END!" (2056 bytes). 115200 8N1.

The port is opened with DTR/RTS de-asserted *before* ``open()`` so the host
never pulses reset. The port is only opened inside ``capture_powerup`` and is
always closed again before it returns.
"""
from __future__ import annotations

from dataclasses import dataclass

import serial
from serial.tools import list_ports as _list_ports

# USB vendor IDs of Arduino boards and common USB-serial bridges on clones.
ARDUINO_VIDS = {0x2341, 0x2A03, 0x1A86, 0x0403, 0x10C4}

HEADER = b"SRAM"
FOOTER = b"END!"
SRAM_BYTES = 2048
FRAME_LEN = len(HEADER) + SRAM_BYTES + len(FOOTER)  # 2056
BAUD = 115200
READ_TIMEOUT_S = 2.0


class CaptureError(Exception):
    """Base class; ``str(err)`` is a user-facing message."""


class PortBusyError(CaptureError):
    pass


class PortMissingError(CaptureError):
    pass


class CaptureTimeoutError(CaptureError):
    pass


class FrameError(CaptureError):
    pass


class ReadMismatchError(CaptureError):
    pass


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str
    is_arduino: bool


def available_ports() -> list[PortInfo]:
    """Enumerate serial ports (does not open them). Arduino-like ports first."""
    ports = [PortInfo(p.device, p.description or p.device,
                      p.vid in ARDUINO_VIDS or "arduino" in (p.description or "").lower())
             for p in _list_ports.comports()]
    return sorted(ports, key=lambda p: (not p.is_arduino, p.device))


def parse_frame(frame: bytes) -> bytes:
    """Validate a full reply frame and return the 2048-byte SRAM payload."""
    if len(frame) != FRAME_LEN:
        raise FrameError(f"Expected {FRAME_LEN} bytes, got {len(frame)}.")
    if frame[: len(HEADER)] != HEADER:
        raise FrameError(f"Bad header {frame[:4]!r} (expected {HEADER!r}). "
                         "Is the SRAM-dump firmware on this board?")
    if frame[-len(FOOTER):] != FOOTER:
        raise FrameError(f"Bad footer {frame[-4:]!r} (expected {FOOTER!r}). "
                         "Data was corrupted or truncated.")
    return frame[len(HEADER): len(HEADER) + SRAM_BYTES]


def _open(port: str) -> serial.Serial:
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = BAUD
    ser.bytesize = serial.EIGHTBITS
    ser.parity = serial.PARITY_NONE
    ser.stopbits = serial.STOPBITS_ONE
    ser.timeout = READ_TIMEOUT_S
    ser.write_timeout = READ_TIMEOUT_S
    # Must be set before open() so the line never toggles (no auto-reset).
    ser.dtr = False
    ser.rts = False
    try:
        ser.open()
    except serial.SerialException as exc:
        msg = str(exc)
        if "PermissionError" in msg or "Access is denied" in msg or "busy" in msg.lower():
            raise PortBusyError(
                f"{port} is busy. Close the Arduino IDE Serial Monitor or any other "
                "program using the port, then try again.") from exc
        if ("FileNotFoundError" in msg or "cannot find" in msg
                or "No such file" in msg or "does not exist" in msg):
            raise PortMissingError(
                f"{port} was not found. Is the USB cable plugged in? Check Device "
                "Manager → Ports (COM & LPT) for the right port name.") from exc
        raise CaptureError(f"Could not open {port}: {msg}") from exc
    return ser


def read_dump(ser: serial.Serial) -> bytes:
    """Request one dump over an already-open port and return the 2048-byte payload."""
    ser.reset_input_buffer()
    ser.write(b"D")
    ser.flush()
    frame = ser.read(FRAME_LEN)
    if len(frame) == 0:
        raise CaptureTimeoutError(
            "Timed out: the device sent nothing. Check the port, that the firmware "
            "is flashed, and that the board is powered.")
    if len(frame) < FRAME_LEN:
        raise CaptureTimeoutError(
            f"Timed out after {len(frame)} of {FRAME_LEN} bytes. Try again; if it "
            "persists, check the cable.")
    return parse_frame(frame)


def capture_powerup(port: str, n_reads: int = 2) -> bytes:
    """Read the dump ``n_reads`` times; return it only if every read is identical."""
    ser = _open(port)
    try:
        reads = [read_dump(ser) for _ in range(n_reads)]
    except serial.SerialException as exc:
        raise CaptureError(f"Serial error on {port}: {exc}") from exc
    finally:
        ser.close()
    if any(r != reads[0] for r in reads[1:]):
        raise ReadMismatchError(
            "The repeated reads were not identical, so the dump is unreliable. "
            "The firmware may have been reset mid-capture. Not saved.")
    return reads[0]
