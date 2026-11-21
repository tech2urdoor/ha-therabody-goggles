"""Checks the frame building and parsing in protocol.py. Needs only Python 3.10+, no Home Assistant and no goggles.

Run: python tests/test_protocol.py
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest
from datetime import datetime

# Load protocol.py on its own: importing the package would pull in Home Assistant.
_PATH = pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "therabody_goggles" / "protocol.py"
_spec = importlib.util.spec_from_file_location("goggles_protocol", _PATH)
assert _spec is not None and _spec.loader is not None
P = importlib.util.module_from_spec(_spec)
sys.modules["goggles_protocol"] = P
_spec.loader.exec_module(P)


def reply(ftype: int, data: list[int]) -> bytes:
    """A frame as the goggles send it: header 0xBB."""
    body = bytes([ftype, len(data), *data])
    return bytes([P.RX, sum(body) & 0xFF]) + body


class Frames(unittest.TestCase):
    def test_handshake_frame(self):
        f = P.frame(P.T_CONNECT, b"Goggles")
        self.assertEqual(f[0], 0xAA)
        self.assertEqual(f[2:4], bytes([0x01, 7]))
        self.assertEqual(f[4:], b"Goggles")
        self.assertEqual(f[1], sum(f[2:]) & 0xFF)

    def test_status_request(self):
        self.assertEqual(P.frame(P.T_STATUS, [1]).hex(" "), "aa 05 03 01 01")

    def test_parse_accepts_good_reply(self):
        self.assertEqual(P.parse(reply(0x08, [1])), (0x08, b"\x01"))

    def test_parse_rejects_bad_checksum_header_and_short(self):
        good = bytearray(reply(0x08, [1]))
        bad = bytes([good[0], (good[1] + 1) & 0xFF, *good[2:]])
        self.assertIsNone(P.parse(bad))
        self.assertIsNone(P.parse(bytes([0xAA, *good[1:]])))
        self.assertIsNone(P.parse(b"\xbb\x01"))

    def test_parse_drops_module_chatter(self):
        # The Bluetooth module sometimes sends plain text with no frame header.
        self.assertIsNone(P.parse(b"AT+MINFO"))

    def test_clock(self):
        self.assertEqual(P.rtc_payload(datetime(2026, 1, 2, 3, 4, 5)), [26, 1, 2, 3, 4, 5])


class Sessions(unittest.TestCase):
    def test_built_in_patterns(self):
        # type, chamber mask, order, inflate, hold, release, heat, motors 1-4, minutes
        self.assertEqual(P.session_payload("smart_relax", 37, 50, 15), [0x81, 0b101, 0, 5, 5, 5, 37, 50, 50, 50, 50, 15])
        self.assertEqual(P.session_payload("focus", 40, 90, 10), [0x82, 0b111, 5, 4, 4, 4, 40, 90, 90, 90, 90, 10])
        self.assertEqual(P.session_payload("sleep", 0, 0, 20), [0x83, 0b001, 0, 6, 6, 6, 0, 0, 0, 0, 0, 20])

    def test_custom_routine(self):
        p = P.session_payload("custom", 43, 90, 5, chambers=[1, 3], order="3-1-2", inflate=8, hold=10, release=2,
                              motors=[2, 4])
        self.assertEqual(p, [0x81, 0b101, 4, 8, 10, 2, 43, 0, 90, 0, 90, 5])

    def test_single_chamber(self):
        for chamber, mask in ((1, 1), (2, 2), (3, 4)):
            self.assertEqual(P.session_payload("custom", 0, 0, 1, chambers=[chamber])[1], mask)

    def test_start_and_stop(self):
        self.assertEqual(P.control_preset("focus", True), [1, 2, 1, 0, 0, 0, 0])
        self.assertEqual(P.control_preset("sleep", False), [1, 4, 0, 0, 0, 0, 0])


class Status(unittest.TestCase):
    # battery, charging, error, motors, heat on, heat C, elapsed hi/lo, chamber, clicks, preset, speeds 1-4, hr flag
    RUNNING = [82, 0, 0, 0x0F, 1, 40, 0x01, 0x2C, 4, 0, 0x81, 90, 90, 90, 90, 0]

    def test_running_session(self):
        s = P.parse_status(bytes(self.RUNNING))
        self.assertTrue(s.running)
        self.assertEqual((s.battery, s.charging, s.error), (82, False, "none"))
        self.assertEqual((s.mode, s.elapsed, s.active_chamber), ("smart_relax", 300, 2))
        self.assertEqual(P.heat_level(s, {"off": 0, "low": 37, "medium": 40, "high": 43}), "medium")
        self.assertEqual(P.vibration_level(s, {"off": 0, "low": 50, "high": 90}), "high")

    def test_button_started_session_and_clicks(self):
        raw = list(self.RUNNING)
        raw[10], raw[9] = 3, 2
        s = P.parse_status(bytes(raw))
        self.assertEqual((s.mode, s.clicks), ("sleep", 2))

    def test_idle_and_charging(self):
        s = P.parse_status(bytes([100, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]))
        self.assertFalse(s.running)
        self.assertEqual((s.mode, s.charging, s.active_chamber), ("off", True, 0))

    def test_short_status(self):
        self.assertIsNone(P.parse_status(b"\x01\x02"))


class Readings(unittest.TestCase):
    def test_heart_rate_frame(self):
        data = [0] * 88
        self.assertEqual(P.parse_heart_rate(bytes(data)), (None, None))
        data[65], data[77] = 64, 31
        self.assertEqual(P.parse_heart_rate(bytes(data)), (64, 31))
        self.assertIsNone(P.parse_heart_rate(bytes(40)))

    def test_firmware(self):
        self.assertEqual(P.parse_firmware(bytes([4, 0, 0xB0, 1, 0x21, 0x67])), "2.1.67")


if __name__ == "__main__":
    unittest.main(verbosity=2)
