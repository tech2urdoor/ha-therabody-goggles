# The SmartGoggles protocol

What first-generation Therabody SmartGoggles (firmware 2.1.67) understand over Bluetooth LE, as this
integration uses it, and what they were seen to do. It's written so that someone could build another
client from it. Anything marked *not seen* is a guess or untested.

## Finding them

- **Name:** `SmartGoggles`. Second-generation goggles advertise `SmartGoggles(2nd Gen)` (*not seen*).
- **Manufacturer data:** company id `0x2082`, whose payload is the last four bytes of the goggles'
  Bluetooth address. The address is public, not random.
- **No pairing or bonding.** Any client can connect. The goggles take requests from whoever connects
  and sends the handshake.
- **They advertise only while awake.** Asleep they're silent and can't be reached at all.

## The link

| | |
|---|---|
| Service | `0000ffe0-0000-1000-8000-00805f9b34fb` |
| Commands | `ffe2`, write without response |
| Answers | `ffe1`, notify |

The goggles also expose Device Information (`180a`) and a service `ff00`, which this integration
doesn't use. A large MTU is fine but not needed: 185 was negotiated by a desktop, and the longest
frame is 92 bytes. ESPHome Bluetooth proxies relay every frame, the long ones included.

Behind the radio is a serial bridge to the goggles' microcontroller. The bridge sometimes sends plain
text of its own (for example `AT+MINFO` just after a connect) with no frame header. Ignore anything
that doesn't parse as a frame.

## Frames

```
header  checksum  type  length  data…
```

- **header:** `AA` from the client, `BB` from the goggles.
- **checksum:** the low byte of the sum of type, length and every data byte.
- **length:** the number of data bytes.

Each command gets an answer of the same type, except where noted. A status read, for example:

```
client   AA 05 03 01 01
goggles  BB …  03 10 <16 bytes of status>
```

## Pacing

**Send one command, wait for its answer, then send the next.** The goggles drop a command that
arrives right behind another. In testing, a start sent with a status read straight after it was
mostly lost: nothing ran and no answer came. Resending didn't help while other writes kept coming.
With a pause after the start, or by waiting for each answer, every start worked first time. Most
likely the bridge or the microcontroller is busy for a moment after a command.

This integration holds one lock round the connection and waits for each answer, up to 5 seconds.

## Connecting

1. Subscribe to notifications on `ffe1`.
2. Send type `01` with the ASCII bytes `Goggles` as data. It's a fixed string, the same for every pair.
   The answer `01` means accepted. A status frame follows by itself.
3. Optionally set the clock, type `06`, and read the firmware, type `20`.

## Commands

| Type | Data sent | Answer |
|---|---|---|
| `01` connect | `Goggles` (ASCII) | `01` accepted |
| `02` control | 7 bytes, below | `01` done, `00` refused |
| `03` status | `01` | 16 bytes, below |
| `05` read preset | slot `01`, `02` or `03` | the slot's session, laid out as for `08` |
| `06` set clock | year − 2000, month, day, hour, minute, second | |
| `08` write session | 12 bytes, below | `01` stored |
| `20` product info | `01` | bytes 4 and 5 are the firmware version in BCD: `21 67` is 2.1.67 |
| `21` heart-rate stream | `01` start, `00` stop | start: no short answer, the stream follows; stop: `00` |

This integration never sends anything else. Types `E0` to `E2` are firmware update; don't send them.

## Starting and stopping a session

A session is written first, then started:

1. **Write the session**, type `08`:

   | Byte | Meaning |
   |---|---|
   | 0 | Session type: `81` Smart Relax, `82` Focus, `83` Sleep. Types `01`–`03` write the three presets the goggles' own button runs instead |
   | 1 | Air chambers, a bit each: `01` chamber 1 (temples), `02` chamber 2 (over the eyes), `04` chamber 3 (beside the nose) |
   | 2 | Chamber order, `0` to `5`: `1-2-3`, `1-3-2`, `2-1-3`, `2-3-1`, `3-1-2`, `3-2-1` |
   | 3, 4, 5 | Seconds each chamber inflates, holds and releases |
   | 6 | Heat in °C: `0` off, or 37, 40, 43 |
   | 7–10 | Speed of vibration motors 1–4: `0` still, 50 low, 90 high. 255 and 254 select two patterned modes, called wave and pulse here (*not seen*) |
   | 11 | Minutes |

2. **Start it**, type `02` with `01, <mode bit>, 01, 00, 00, 00, 00`. The mode bit is `01` Smart Relax,
   `02` Focus, `04` Sleep, matching the type written.
3. **Stop it** with the same control and `00` in the third byte.

While the goggles charge, the write is accepted but the start is refused (`00`) and nothing moves.

Any chamber, order and timing can be written under any of the three types; a single chamber on its
own runs under each of them. The type sets which mode light shows and what the status reports. The
built-in presets read back with `05` hold these patterns, and this integration's modes use them:

| Type | Chambers | Order | Seconds | Heat |
|---|---|---|---|---|
| Smart Relax | 1 and 3 | `1-2-3` | 5, 5, 5 | 37 |
| Focus | 1, 2 and 3 | `3-2-1` | 4, 4, 4 | 40 |
| Sleep | 1 | `1-2-3` | 6, 6, 6 | off |

Each preset runs for 15 minutes.

## Status

The 16 data bytes of a status answer. The goggles also push one by themselves whenever something
changes: a button press, a step of heat, the end of a session.

| Byte | Meaning |
|---|---|
| 0 | Battery, % |
| 1 | `1` while charging |
| 2 | Error code, `0` in normal use. This integration reads it as bits: `1` heater temperature, `2` battery temperature, `4` heart-rate module (*not seen non-zero*) |
| 3 | Vibration motors running, a bit each |
| 4 | `1` while heating |
| 5 | Heat setting, °C |
| 6, 7 | Seconds into the session, high byte first |
| 8 | Air chamber state: `0` released; `1` inflating and `2` holding chamber 1; `4` and `8` chamber 2; `16` and `32` chamber 3 |
| 9 | Power-button presses while connected, below |
| 10 | What's running: `0` nothing; `01`–`03` a session started with the goggles' button (Smart Relax, Focus, Sleep); `81`–`83` one started over Bluetooth, the type it was written with |
| 11–14 | Speed of motors 1–4 |
| 15 | Not understood |

## Heart rate

Type `21` with `01` starts the stream; no session is needed. A frame then arrives about every 1.2
seconds with 88 data bytes, mostly the optical sensor's raw waveform. Two bytes carry the results:

- data byte 65: heart rate, beats per minute;
- data byte 77: heart rate variability, RMSSD in milliseconds.

Both read `0` until there's a reading. Heart rate appeared about 5 seconds after the goggles went on,
RMSSD after about 25 seconds. When they come off, heart rate goes back to `0`. `21` with `00` stops
the stream.

Streaming keeps the goggles awake and connected, and cost about 1 % of battery every 5 minutes.

## Buttons

**Power, while a client is connected:** a short press does nothing on the goggles. Status byte 9 shows
the count instead, `1` for a single press, `2` for a double and so on, and the goggles push a status
frame as it changes. About 2 seconds later it goes back to `0`. A double press reads `1` then `2`, so
wait a moment after the last rise before deciding. A long press does nothing. So while a client holds
the connection, the power button can't switch the goggles off.

**Power, with nothing connected:** with the light off it wakes them; with the light on it switches
them off. A client never sees these.

**Heat:** during a session each press steps the heat 37 → 40 → 43 °C → off, with a beep. Pressed while
idle, it changes the level the next button-started session uses. Either way a status frame is
pushed.

**Vibration:** during a session each press steps the motors 50 → 90 → off. Idle presses change the
stored level too.

**Lights:** a mode light by the power button shows the running mode (seen lit for Smart Relax,
solid and flashing), and a light by the heat button is on while heating. There are no commands for
the lights; they follow what the goggles are doing.

## Sleep and wake

- Off the charger and left alone, the goggles go to sleep within a few minutes.
- When a client lets go, they went to sleep about 3 minutes later.
- Worn and connected with the heart-rate stream running, they stayed awake.
- Taking them off the charger wakes them. So does a press of power while the light is off.
- Nothing over Bluetooth wakes them: asleep, they don't advertise or accept connections.

## Not covered

- Control types other than `01` (the preset control above) with type `02`: *not tried*, including
  changing heat or vibration in the middle of a session.
- Firmware update.

---

This document describes the goggles' observable behaviour, for interoperability. It contains no code,
text or artwork from Therabody's software. See the README's
[Interoperability and lawful use](../README.md#interoperability-and-lawful-use).
