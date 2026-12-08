"""Chroma 51101-8 (8-Logger) serial protocol.

Reference: EN_51101-8_51101C-8_UserManual_202402.pdf, chapter 3.
115200 8-N-1, address 0xA5, CRC-16 (poly 0xA001, init 0xFFFF, low byte first).
"""
from __future__ import annotations

import struct
import threading
from dataclasses import dataclass

import serial
import serial.tools.list_ports

ADDRESS = 0xA5
BAUD = 115200

# Command prefixes (top two bits of the code byte)
READ = 0x00
RESP_READ = 0x40
WRITE = 0x80
RESP_WRITE = 0xC0

# Info codes
SENSOR_DATA = 0x00
SENSOR_TYPE = 0x02
FILTER = 0x04
DEV_ADDRESS = 0x10
INIT_STATUS = 0x12
FATAL_ERROR = 0x13
MODEL = 0x14
FW_VERSION = 0x15
CMD_ERROR = 0x3F  # 0xFF with prefix ignored

BY_DEVICE = 0x80

SENSOR_TYPES = {
    0x00: "T", 0x01: "K", 0x02: "B", 0x03: "E", 0x04: "J",
    0x05: "N", 0x06: "R", 0x07: "S", 0x09: "IA-3 (A)", 0x0B: "VA-10 (V)",
}
TC_TYPES = {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07}

FILTERS = {0: "None", 1: "MV 2", 2: "MV 4", 3: "MV 8", 4: "MV 16", 5: "MV 32"}

INIT_STATES = {0: "Warming up", 1: "Ready", 2: "System reset"}

# Special raw sensor values
SPECIAL = {
    0x80000000: "OPEN",
    0x80000001: "OVL-",
    0x80000002: "OVR-",
    0x7FFFFFFF: "N/A",
    0x7FFFFFFE: "OVL+",
    0x7FFFFFFD: "OVR+",
}

# Data length (bytes) of a response, per info code
_RESP_LEN = {
    SENSOR_TYPE: 1, FILTER: 1, DEV_ADDRESS: 1, INIT_STATUS: 1,
    FATAL_ERROR: 1, MODEL: 1, FW_VERSION: 2, CMD_ERROR: 1,
}


class LoggerError(Exception):
    pass


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def build_packet(code: int, data: bytes = b"") -> bytes:
    body = bytes([ADDRESS, code]) + data
    c = crc16(body)
    return body + bytes([c & 0xFF, c >> 8])


@dataclass
class Reading:
    """One channel reading. value is None when status is a special code."""
    value: float | None
    status: str = ""  # "" when valid, else OPEN / OVL+ / ...

    def text(self, fmt: str = "{:.2f}") -> str:
        return self.status if self.value is None else fmt.format(self.value)


def decode_value(raw: bytes) -> Reading:
    u = struct.unpack(">I", raw)[0]
    if u in SPECIAL:
        return Reading(None, SPECIAL[u])
    return Reading(struct.unpack(">i", raw)[0] / 10000.0)


@dataclass
class DeviceInfo:
    channels: int
    firmware: str
    status: str
    fatal: int
    filter: int


def list_ports() -> list[tuple[str, str]]:
    return [(p.device, p.description) for p in serial.tools.list_ports.comports()]


class Logger51101:
    """Thread-safe driver for one 51101-8 on a COM port."""

    def __init__(self, port: str, timeout: float = 0.3):
        self.port = port
        self.timeout = timeout
        self._lock = threading.Lock()
        self._ser = self._open()
        self.channels = 8

    def _open(self) -> serial.Serial:
        return serial.Serial(self.port, BAUD, bytesize=8, parity="N",
                             stopbits=1, timeout=self.timeout)

    def close(self) -> None:
        with self._lock:
            if self._ser.is_open:
                self._ser.close()

    def reopen(self) -> None:
        """Close and reopen the COM port (after a USB drop-out), then check the logger answers."""
        with self._lock:
            try:
                self._ser.close()
            except (OSError, serial.SerialException):
                pass
            self._ser = self._open()
        if not self.ping():
            raise LoggerError("Logger did not answer after reconnect")

    # ---- low level -------------------------------------------------------
    def _transact(self, code: int, data: bytes = b"", resp_len: int | None = None) -> bytes:
        info = code & 0x3F
        pkt = build_packet(code, data)
        with self._lock:
            self._ser.reset_input_buffer()
            self._ser.write(pkt)
            head = self._ser.read(2)
            if len(head) < 2:
                raise LoggerError("No response from logger")
            if head[0] != ADDRESS:
                raise LoggerError(f"Bad address byte 0x{head[0]:02X}")
            r_info = head[1] & 0x3F
            n = _RESP_LEN[CMD_ERROR] if r_info == CMD_ERROR else (
                resp_len if resp_len is not None else _RESP_LEN[info])
            rest = self._ser.read(n + 2)
        if len(rest) < n + 2:
            raise LoggerError("Short response from logger")
        payload, crc_bytes = rest[:n], rest[n:]
        if crc16(head + payload) != (crc_bytes[0] | crc_bytes[1] << 8):
            raise LoggerError("CRC error in response")
        if r_info == CMD_ERROR:
            raise LoggerError(_describe_cmd_error(payload[0]))
        expected = (code & 0xC0) | 0x40  # READ->RESP_READ, WRITE->RESP_WRITE
        if (head[1] & 0xC0) != expected or r_info != info:
            raise LoggerError(f"Unexpected response code 0x{head[1]:02X}")
        return payload

    # ---- reads -------------------------------------------------------------
    def ping(self) -> bool:
        return self._transact(READ | DEV_ADDRESS) == bytes([ADDRESS])

    def info(self) -> DeviceInfo:
        model = self._transact(READ | MODEL)[0]
        self.channels = (model & 0x3F) + 1
        fw = self._transact(READ | FW_VERSION)
        fw_s = ".".join(str(n) for n in (fw[0] >> 4, fw[0] & 0xF, fw[1] >> 4, fw[1] & 0xF))
        st = self._transact(READ | INIT_STATUS)[0]
        fatal = self._transact(READ | FATAL_ERROR)[0]
        flt = self._transact(READ | FILTER)[0]
        return DeviceInfo(self.channels, fw_s, INIT_STATES.get(st, f"0x{st:02X}"), fatal, flt)

    def read_all(self) -> list[Reading]:
        payload = self._transact(READ | SENSOR_DATA, bytes([BY_DEVICE]),
                                 resp_len=4 * self.channels)
        return [decode_value(payload[i:i + 4]) for i in range(0, len(payload), 4)]

    def read_channel(self, ch: int) -> Reading:
        return decode_value(self._transact(READ | SENSOR_DATA, bytes([ch & 0x07]), resp_len=4))

    def sensor_type(self, ch: int) -> int:
        return self._transact(READ | SENSOR_TYPE, bytes([ch & 0x07]))[0]

    def filter(self) -> int:
        return self._transact(READ | FILTER)[0]

    # ---- writes (stored in logger non-volatile memory) ---------------------
    def set_sensor_type(self, ch: int, stype: int) -> None:
        if stype not in SENSOR_TYPES:
            raise ValueError(f"Invalid sensor type {stype}")
        self._transact(WRITE | SENSOR_TYPE, bytes([ch & 0x07, stype]))
        if self.sensor_type(ch) != stype:
            raise LoggerError(f"CH{ch + 1} type did not verify")

    def set_filter(self, setting: int) -> None:
        if setting not in FILTERS:
            raise ValueError(f"Invalid filter {setting}")
        self._transact(WRITE | FILTER, bytes([setting]))
        if self.filter() != setting:
            raise LoggerError("Filter did not verify")


def _describe_cmd_error(b: int) -> str:
    kind = {0: "wrong info code/data", 1: "packet timeout",
            2: "code is read-only", 3: "code is write-only"}[b & 0x03]
    return f"Logger command error: {kind}" + (" (CRC error)" if b & 0x04 else "")
