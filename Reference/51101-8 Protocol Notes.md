# Chroma 51101-8 (8-Logger) – Protocol Notes

Source: `EN_51101-8_51101C-8_UserManual_202402.pdf` (v1.6), Ch. 3. The protocol chapter is identical in `EN_51101-8_UserManual_202401.pdf`. The 51101C-8 differs from the 51101-8 only in its temperature accuracy.

## Link
- USB enumerates as a virtual COM port. On this PC it's a Prolific PL2303 on **COM5**.
- **115200 bps, 8-N-1**. The PC always asks and the logger answers.
- Address byte is always `0xA5`. The logger silently ignores a packet with a wrong address or a bad CRC.
- The logger sends `0xFF` (Command Error) for a bad code or data, or for a packet timeout (>100 ms between bytes).

## Packet
`A5 | cmd(2 bits) + code(6 bits) | data (MSB first) | CRC-L CRC-H`

| Top 2 bits | Meaning |
|---|---|
| 00 | Read (PC → logger) |
| 01 | Read response |
| 10 | Write (PC → logger) |
| 11 | Write response (echo) |

CRC is CRC-16/Modbus: init 0xFFFF, polynomial 0xA001, low byte sent first. It's computed over every byte before the CRC. All five examples in the manual check out.

## Codes
| Code | Name | R/W | Data |
|---|---|---|---|
| 0x00 | Sensor data | R | Request ID0: bits 0–2 = channel 0–7, bits 6–7 = 00 for one channel, 10 for all channels. Reply is 4 bytes per channel, a signed int32 ÷ 10000. |
| 0x02 | Sensor type* | R/W | Read: ID0 = channel. Write: ID0 = channel, ID1 = type. 0 T, 1 K, 2 B, 3 E, 4 J, 5 N, 6 R, 7 S, 9 IA-3 current, 0x0B VA-10 voltage. |
| 0x04 | Filter* | R/W | 0 none, then moving average of 2 / 4 / 8 / 16 / 32. |
| 0x10 | Address | R | Returns 0xA5. Doubles as the "are you there?" ping. |
| 0x12 | Init status | R | 0 warming up, 1 ready, 2 system reset. |
| 0x13 | Fatal error | R | 0 = normal. |
| 0x14 | Model | R | Bits 0–5 = number of channels − 1. |
| 0x15 | Firmware | R | 2 bytes, one nibble per field (a.b.c.d). |

\* Writes are stored in the logger's non-volatile memory and survive power-off.

Special sensor values:

| Raw value | Meaning |
|---|---|
| 0x80000000 | Thermocouple open |
| 0x80000001 / 0x7FFFFFFE | Overload, negative / positive |
| 0x80000002 / 0x7FFFFFFD | Over range, negative / positive |
| 0x7FFFFFFF | Channel not available |

Maximum rate is 5 samples per second per channel.

## Unit on COM5 (read 2026-12-03)
- **Model:** 0x87, i.e. 8 channels.
- **Firmware:** 0x2000, i.e. 2.0.0.0.
- **Status:** Ready. No fatal error.
- **Filter:** moving average of 2.
- **Channels:** CH1–8 all set to T-type. All read as thermocouple open, since nothing was connected.

## Vendor option
Chroma also supplies `Chroma8TDL.dll` (a VB2005 .NET library) and an IVI driver on the logger's CD. Neither is installed on this PC, and the logger software doesn't need them because it uses the raw protocol.
