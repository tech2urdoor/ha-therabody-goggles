"""SmartGoggles wire protocol over Bluetooth LE. docs/protocol.md describes it in full.

Every frame is ``header, checksum, type, length, data`` where checksum is the low byte of the sum of
type, length and data. The phone sends header 0xAA on characteristic FFE2; the goggles answer with
header 0xBB on FFE1. The connect handshake is the fixed ASCII string "Goggles"; there is no key.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

TX, RX = 0xAA, 0xBB

T_CONNECT = 0x01
T_CONTROL = 0x02
T_STATUS = 0x03
T_READ_PRESET = 0x05
T_SET_RTC = 0x06
T_SET_PRESET = 0x08
T_PRODUCT = 0x20
T_HEART_RATE = 0x21  # data 01 starts the PPG stream, 00 stops it

CONTROL_PRESET = 1

# mode -> (session type, control bit, chamber mask, chamber order, inflate/hold/release seconds). The air patterns are
# the ones the goggles' own built-in presets hold, read back from them with type 05.
MODE_TABLE = {
    "smart_relax": (0x81, 1, 0b101, 0, 5),
    "focus": (0x82, 2, 0b111, 5, 4),
    "sleep": (0x83, 4, 0b001, 0, 6),
    # A routine of your own: its air pattern and motors come from the Custom settings. It runs as a Smart Relax session
    # (that mode's light shows); the type seems only to label the session, since the pattern travels with it.
    "custom": (0x81, 1, 0b101, 0, 5),
}
# Value in the status frame's preset byte -> mode: 1-3 for a session started with the goggles' own button, 0x81-0x83
# for one started over Bluetooth (the type it was written with).
STATUS_PRESET = {1: "smart_relax", 2: "focus", 3: "sleep", 0x81: "smart_relax", 0x82: "focus", 0x83: "sleep"}

ERRORS = {
    0: "none", 1: "heater_temperature", 2: "battery_temperature", 3: "battery_and_heater_temperature",
    4: "heart_rate_module", 5: "heater_and_heart_rate_module", 6: "battery_and_heart_rate_module",
    7: "battery_heater_and_heart_rate_module",
}


def frame(ftype: int, data: bytes | list[int]) -> bytes:
    body = bytes([ftype, len(data)]) + bytes(data)
    return bytes([TX, sum(body) & 0xFF]) + body


def parse(raw: bytes) -> tuple[int, bytes] | None:
    """Return (type, payload) for a valid notification, else None."""
    if len(raw) < 5 or raw[0] != RX:
        return None
    if (sum(raw[2:]) & 0xFF) != raw[1]:
        return None
    return raw[2], bytes(raw[4:4 + raw[3]])


def rtc_payload(now: datetime) -> list[int]:
    return [now.year - 2000, now.month, now.day, now.hour, now.minute, now.second]


# Air-chamber orders the goggles take, by value (0-5).
CHAMBER_ORDERS = ["1-2-3", "1-3-2", "2-1-3", "2-3-1", "3-1-2", "3-2-1"]


def session_payload(mode: str, heat_c: int, vibration: int, minutes: int, *, chambers: list[int] | None = None,
                    order: str | None = None, inflate: int | None = None, hold: int | None = None,
                    release: int | None = None, motors: list[int] | None = None) -> list[int]:
    """The `08` session write. The mode gives the type (which mode light shows) and its built-in air pattern; any of the
    keyword parts replace that part of the pattern: which chambers inflate (1-3), their order, the seconds each
    inflates, holds and releases, and which of the four vibration motors run (the rest stay at 0)."""
    ptype, _, mask, seq, secs = MODE_TABLE[mode]
    if chambers is not None:
        mask = sum(1 << (c - 1) for c in set(chambers))
    if order is not None:
        seq = CHAMBER_ORDERS.index(order)
    speeds = [vibration if (motors is None or m in motors) else 0 for m in (1, 2, 3, 4)]
    return [ptype, mask, seq, inflate or secs, hold or secs, release or secs, heat_c, *speeds, minutes]


def control_preset(mode: str, enabled: bool) -> list[int]:
    return [CONTROL_PRESET, MODE_TABLE[mode][1], 1 if enabled else 0, 0, 0, 0, 0]


@dataclass
class Status:
    battery: int
    charging: bool
    error: str
    motors_on: int
    heat_on: bool
    heat_temperature: int
    elapsed: int
    chamber_raw: int
    preset_raw: int
    motor_speeds: list[int] = field(default_factory=list)
    clicks: int = 0  # power-button presses (1 single, 2 double...), held ~2 s; reported instead of acted on while connected

    @property
    def running(self) -> bool:
        return self.preset_raw != 0

    @property
    def mode(self) -> str:
        if not self.running:
            return "off"
        return STATUS_PRESET.get(self.preset_raw, "unknown")

    @property
    def active_chamber(self) -> int:
        c = self.chamber_raw
        if c == 0:
            return 0
        if c < 4:
            return 1
        if c < 16:
            return 2
        return 3


def parse_status(p: bytes) -> Status | None:
    if len(p) < 15:
        return None
    return Status(
        battery=p[0], charging=p[1] == 1, error=ERRORS.get(p[2], "unknown"), motors_on=p[3],
        heat_on=p[4] == 1, heat_temperature=p[5], elapsed=(p[6] << 8) | p[7], chamber_raw=p[8],
        preset_raw=p[10], motor_speeds=list(p[11:15]), clicks=p[9],
    )


def heat_level(s: Status, levels: dict[str, int]) -> str:
    """The heat setting a status shows, as a key of levels (the heat button steps through these)."""
    if not s.heat_on:
        return "off"
    return next((k for k, v in levels.items() if v == s.heat_temperature), "unknown")


def vibration_level(s: Status, levels: dict[str, int]) -> str:
    """The vibration setting a status shows, as a key of levels (the vibration button steps through these)."""
    if not s.motors_on:
        return "off"
    speed = max(s.motor_speeds or [0])
    return next((k for k, v in levels.items() if v == speed and k != "off"), "unknown")


def parse_heart_rate(p: bytes) -> tuple[int | None, int | None] | None:
    """Heart rate (bpm) and RMSSD (ms) from a heart-rate stream frame; 0 means no reading yet, given as None.

    The frame carries 88 data bytes, one every ~1.2 s: mostly the raw PPG waveform, heart rate at data[65] and RMSSD at
    data[77]. Both read 0 until the goggles are worn; heart rate appears about 5 s after they go on, RMSSD after about
    25 s.
    """
    if len(p) < 78:
        return None
    return (p[65] or None, p[77] or None)


def parse_firmware(p: bytes) -> str | None:
    if len(p) < 6:
        return None
    v = int(f"{(p[4] << 8) | p[5]:x}")
    return f"{v // 1000}.{v % 1000 // 100}.{v % 100}"
