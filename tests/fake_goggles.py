"""Pretend SmartGoggles: the other end of the Bluetooth protocol, for tests. No radio, no real goggles.

It copies what real first-generation goggles (firmware 2.1.67) were seen to do, as docs/protocol.md describes, and says
below where it has to guess. Frames are built and checked here with their own code, not protocol.py's, so a mistake in
the integration's framing shows up as a test failure instead of being copied into the answer.

Seen on real goggles, and copied here:
- The handshake is the ASCII string "Goggles"; the answer is 01 and a status frame follows unasked.
- On connect the Bluetooth module also sends the text AT+MINFO with no frame header.
- 08 (store the session) answers 01. 02 (control) answers 01 done or 00 refused, and a start is refused on the charger.
- 03 answers 16 status bytes. Every change (a button press included) pushes a status frame unasked.
- 20 answers product info with the firmware in BCD in bytes 4 and 5.
- 21 with 01 starts the heart-rate stream and gets no short answer; 21 with 00 stops it and answers 00.
- While connected a press of the power button only counts in status byte 9 (1 single, 2 double), back to 0 about 2 s
  later. The heat and vibration buttons act by themselves: in a session heat steps 37 -> 40 -> 43 -> off,
  vibration 50 -> 90 -> off.
- A command sent right behind another without waiting for its answer can be dropped (drop_next models a lost
  answer, and the status frame pushed right behind it is lost with it).

Guessed, since nothing showed it:
- 06 (set the clock) answers 01. The real answer was never recorded; the integration doesn't need one.
- A stop ends the session only when its mode bit is the running session's. It answers 01 either way.
- How the chamber byte steps through a session, and the battery, which doesn't drain.
- What a second start during a session does. The goggles here restart the session with the new settings, the worst
  case, since that would run the heat for longer than asked.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace

ADDRESS = "AA:BB:CC:DD:12:34"  # made up
NAME = "SmartGoggles"
FIRMWARE = (0x21, 0x67)  # 2.1.67, the firmware docs/protocol.md was written from

TX, RX = 0xAA, 0xBB
MODE_BIT = {0x81: 1, 0x82: 2, 0x83: 4, 1: 1, 2: 2, 3: 4}
BUTTON_PRESETS = {1: (0x01, 0b101, 0, 5, 37, 50), 2: (0x02, 0b111, 5, 4, 40, 50), 3: (0x03, 0b001, 0, 6, 0, 0)}
HEAT_STEPS = [37, 40, 43, 0]
VIBRATION_STEPS = [50, 90, 0]


def goggles_frame(ftype: int, data: bytes | list[int]) -> bytes:
    """A frame as the goggles send it: BB, checksum, type, length, data."""
    body = bytes([ftype, len(data), *data])
    return bytes([RX, sum(body) & 0xFF]) + body


def read_phone_frame(raw: bytes) -> tuple[int, bytes]:
    """Check and split a frame the phone (the integration) wrote. A bad one fails the test."""
    assert raw[0] == TX, f"phone frames start AA, got {raw.hex(' ')}"
    assert raw[1] == sum(raw[2:]) & 0xFF, f"bad checksum in {raw.hex(' ')}"
    assert raw[3] == len(raw) - 4, f"length byte wrong in {raw.hex(' ')}"
    return raw[2], bytes(raw[4:])


class FakeGoggles:
    """One pair of goggles. Tests drive it (press buttons, tick time, drop the link) and read what it was sent."""

    def __init__(self) -> None:
        self.awake = True  # advertising; asleep, nothing can connect
        self.battery = 80
        self.charging = False
        self.error = 0
        self.in_range = True
        self.connect_failures = 0  # the next N connects fail
        self.refuse_handshake = False
        self.refuse_start = False  # refuse the next start even off the charger
        self.drop_next: set[int] = set()  # frame types whose next answer is lost
        self.silent: set[int] = set()  # frame types never answered
        self.missed: set[int] = set()  # frame types they never get, as when a command comes right behind another
        self.received: list[tuple[int, bytes]] = []
        self.connects = 0
        self.streaming = False
        self.clicks = 0
        # What a session would run with: the last 08 written, or a built-in preset.
        self.stored: dict | None = None
        self.idle_heat = 37
        self.idle_vibration = 50
        self.session: dict | None = None
        self.client: FakeBleakClient | None = None

    # ---- what the tests read ----

    @property
    def starts(self) -> list[bytes]:
        """Every control write that asked to start a session, accepted or not."""
        return [d for t, d in self.received if t == 0x02 and d[0] == 1 and d[2] == 1]

    def stores_written(self) -> int:
        """How many session writes (08) arrived."""
        return self.count(0x08)

    def count(self, ftype: int) -> int:
        return sum(1 for t, _ in self.received if t == ftype)

    @property
    def stops(self) -> list[bytes]:
        return [d for t, d in self.received if t == 0x02 and d[0] == 1 and d[2] == 0]

    @property
    def running(self) -> bool:
        return self.session is not None

    @property
    def connected(self) -> bool:
        return self.client is not None and self.client.is_connected

    def status_bytes(self) -> list[int]:
        s = self.session
        if s is None:
            return [self.battery, int(self.charging), self.error, 0, 0, 0, 0, 0, 0, self.clicks, 0, 0, 0, 0, 0,
                    int(self.streaming)]
        speeds = s["speeds"]
        motors = sum(1 << i for i, v in enumerate(speeds) if v)
        return [self.battery, int(self.charging), self.error, motors, int(s["heat"] > 0), s["heat"],
                s["elapsed"] >> 8, s["elapsed"] & 0xFF, self._chamber(), self.clicks, s["type"], *speeds,
                int(self.streaming)]

    def _chamber(self) -> int:
        s = self.session
        chambers = [c for c in range(3) if s["mask"] & (1 << c)]
        if not chambers:
            return 0
        step = (s["elapsed"] // max(s["secs"], 1)) % (len(chambers) * 3)
        chamber, phase = chambers[step // 3], step % 3
        return 0 if phase == 2 else (1 << (chamber * 2)) * (2 if phase == 1 else 1)

    # ---- the Bluetooth side ----

    async def connect(self, disconnected_callback: Callable) -> FakeBleakClient:
        """What establish_connection does: fails when they're asleep, out of range or told to."""
        await asyncio.sleep(0)
        if not self.awake or not self.in_range:
            raise TimeoutError("no answer to connect")
        if self.connect_failures:
            self.connect_failures -= 1
            raise TimeoutError("connect failed")
        self.connects += 1
        self.streaming = False
        self.client = FakeBleakClient(self, disconnected_callback)
        return self.client

    def _send(self, raw: bytes) -> None:
        client = self.client
        if client is None or not client.is_connected or client.notify is None:
            return
        cb = client.notify
        asyncio.get_running_loop().call_soon(lambda: client.is_connected and cb(None, bytearray(raw)))

    def _answer(self, ftype: int, data: list[int] | bytes) -> bool:
        """Send an answer, unless it is to be lost. Says whether it went."""
        if ftype in self.silent:
            return False
        if ftype in self.drop_next:
            self.drop_next.discard(ftype)
            return False
        self._send(goggles_frame(ftype, data))
        return True

    def push_status(self) -> None:
        self._send(goggles_frame(0x03, self.status_bytes()))

    def written(self, raw: bytes) -> None:
        ftype, data = read_phone_frame(raw)
        self.received.append((ftype, data))
        assert ftype not in (0xE0, 0xE1, 0xE2), "firmware-update frame sent"
        if ftype in self.missed:
            return
        if ftype == 0x01:
            self._send(b"AT+MINFO")
            ok = data == b"Goggles" and not self.refuse_handshake
            self._answer(0x01, [1 if ok else 0])
            if ok:
                self.push_status()
        elif ftype == 0x03:
            self._answer(0x03, self.status_bytes())
        elif ftype == 0x06:
            self._answer(0x06, [1])
        elif ftype == 0x08:
            assert len(data) == 12, f"session write is 12 bytes, got {len(data)}"
            t, mask, order, inflate, hold, release, heat, *rest = data
            self.stored = {"type": t, "mask": mask, "order": order, "secs": inflate, "hold": hold,
                           "release": release, "heat": heat, "speeds": list(rest[:4]), "minutes": rest[4]}
            self._answer(0x08, [1])
        elif ftype == 0x02:
            self._control(data)
        elif ftype == 0x20:
            self._answer(0x20, [4, 0, 0xB0, 1, *FIRMWARE])
        elif ftype == 0x21:
            if data[:1] == b"\x01":
                self.streaming = True  # no short answer: the stream follows
            else:
                self.streaming = False
                self._answer(0x21, [0])

    def _control(self, data: bytes) -> None:
        assert len(data) == 7, f"control is 7 bytes, got {len(data)}"
        ctype, value, enabled = data[0], data[1], data[2]
        if ctype != 1:
            self._answer(0x02, [0])
            return
        if enabled:
            stored = self.stored
            if self.charging or self.refuse_start or stored is None or MODE_BIT.get(stored["type"]) != value:
                self.refuse_start = False
                self._answer(0x02, [0])
                return
            self.session = {**stored, "elapsed": 0}
            sent = self._answer(0x02, [1])
        else:
            if self.session is not None and MODE_BIT.get(self.session["type"]) == value:
                self.session = None
            sent = self._answer(0x02, [1])
        if sent:  # a lost answer loses the status frame pushed right behind it too
            self.push_status()

    # ---- what a person or time does ----

    def tick(self, seconds: int) -> None:
        """Let a running session run on. It ends by itself when its minutes are up."""
        if self.session is None:
            return
        self.session["elapsed"] += seconds
        if self.session["elapsed"] >= self.session["minutes"] * 60:
            self.session = None
        self.push_status()

    def press_power(self, presses: int = 1) -> None:
        """While connected, a press only counts in the status; disconnected it would switch them on or off."""
        if not self.connected:
            self.awake = not self.awake
            return
        for n in range(1, presses + 1):
            self.clicks = n
            self.push_status()

    def clicks_expire(self) -> None:
        """About 2 s after the last press the count reads 0 again."""
        self.clicks = 0
        self.push_status()

    def button_session(self, preset: int = 1) -> None:
        """A session started by the goggles' own buttons (status preset byte 1-3)."""
        t, mask, order, secs, heat, vib = BUTTON_PRESETS[preset]
        self.session = {"type": t, "mask": mask, "order": order, "secs": secs, "hold": secs, "release": secs,
                        "heat": heat, "speeds": [vib] * 4, "minutes": 15, "elapsed": 0}
        self.push_status()

    def session_unannounced(self, preset: int = 1) -> None:
        """A button session whose pushed status frame was lost: only a fresh read shows it."""
        client, self.client = self.client, None
        self.button_session(preset)
        self.client = client

    def press_heat(self) -> None:
        s = self.session
        if s is None:
            self.idle_heat = HEAT_STEPS[(HEAT_STEPS.index(self.idle_heat) + 1) % len(HEAT_STEPS)]
            return
        s["heat"] = HEAT_STEPS[(HEAT_STEPS.index(s["heat"]) + 1) % len(HEAT_STEPS)] if s["heat"] in HEAT_STEPS else 37
        self.push_status()

    def press_vibration(self) -> None:
        s = self.session
        if s is None:
            return
        level = max(s["speeds"])
        nxt = VIBRATION_STEPS[(VIBRATION_STEPS.index(level) + 1) % 3] if level in VIBRATION_STEPS else 50
        s["speeds"] = [nxt] * 4
        self.push_status()

    def plug_in(self, charging: bool = True) -> None:
        self.charging = charging
        self.push_status()

    def heart_rate(self, bpm: int, rmssd: int = 0) -> None:
        """One heart-rate stream frame, if the stream is on. 88 data bytes, bpm at 65, RMSSD at 77."""
        if not self.streaming:
            return
        data = [0] * 88
        data[65], data[77] = bpm, rmssd
        self._send(goggles_frame(0x21, data))

    def drop_link(self) -> None:
        """The radio link goes, as when they move out of range or the proxy drops it."""
        if self.client is not None:
            self.client.lose()

    def fall_asleep(self) -> None:
        """They switch themselves off a few minutes after the link drops, and stop advertising."""
        self.drop_link()
        self.session = None
        self.awake = False


class FakeBleakClient:
    """What the integration's GogglesClient sees of a BleakClient."""

    def __init__(self, goggles: FakeGoggles, disconnected_callback: Callable) -> None:
        self._goggles = goggles
        self._disconnected_callback = disconnected_callback
        self.is_connected = True
        self.notify: Callable | None = None

    async def start_notify(self, uuid: str, callback: Callable) -> None:
        assert uuid == "0000ffe1-0000-1000-8000-00805f9b34fb"
        self.notify = callback

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool = False) -> None:
        from bleak.exc import BleakError

        assert uuid == "0000ffe2-0000-1000-8000-00805f9b34fb"
        if not self.is_connected:
            raise BleakError("Not connected")
        self._goggles.written(bytes(data))

    async def disconnect(self) -> None:
        self.lose()

    def lose(self) -> None:
        if not self.is_connected:
            return
        self.is_connected = False
        self._goggles.streaming = False
        self._disconnected_callback(self)


def service_info(address: str = ADDRESS, name: str = NAME, when: float = 0.0) -> SimpleNamespace:
    """What Home Assistant's Bluetooth stack last heard: enough for the coordinator."""
    return SimpleNamespace(address=address, name=name, time=when, connectable=True)
