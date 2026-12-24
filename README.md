<img src="custom_components/therabody_goggles/brand/icon.png" alt="" width="96" align="right">

# Therabody SmartGoggles for Home Assistant

Run Therabody SmartGoggles from Home Assistant over Bluetooth: start and stop sessions, choose heat,
vibration and air pressure, build routines of your own, and read the battery, heart rate and HRV.
There is no app, account, cloud or key in it. The goggles talk to Home Assistant directly, through a
Bluetooth adapter or an ESPHome Bluetooth proxy. It's a community project and is
[not affiliated with Therabody](#interoperability-and-lawful-use).

> [!WARNING]
> **Status: early, and run on one pair only.** On first-generation SmartGoggles (firmware 2.1.67),
> through ESPHome Bluetooth proxies on Home Assistant 2026.11, sessions start and stop and heart rate
> streams. Some of what 0.4.0 adds has only run from a test script, not yet through Home Assistant.
> The table under [What has been seen](#what-has-been-seen) keeps score.

**Home Assistant can't wake the goggles.** They go to sleep a few minutes after they come off the
charger or are left alone, and while asleep they don't listen to anything. A press of their power
button, or taking them off the charger, wakes them. [More under Limits](#limits).

## What you need

- Home Assistant with Bluetooth that can make connections, within range of where the goggles are
  worn: a Bluetooth adapter on the Home Assistant machine, or an
  [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) with active
  connections on. A proxy in the bedroom works well.
- The goggles. No pairing, account or key is needed. If the Therabody app is connected to them,
  close it first so Home Assistant can connect.

## Install

Needs Home Assistant 2025.6 or newer. With real goggles it has only been run on 2026.11. With pretend
ones the tests pass on 2025.6, 2026.10 and 2026.12.

### With HACS

1. In HACS, open the menu, choose **Custom repositories**, and add
   `https://github.com/tech2urdoor/ha-therabody-goggles` as an **Integration**.
2. Find **Therabody SmartGoggles** and download it.
3. Restart Home Assistant.

Home Assistant 2026.11 replaced HACS with its own Marketplace. It takes the same custom repository.

### By hand

Copy `custom_components/therabody_goggles` into the `custom_components` folder of your Home Assistant
configuration, then restart.

### Then

Wake the goggles (press the power button, or take them off the charger). Home Assistant finds them by
their Bluetooth name and offers them under **Settings → Devices & services**. If it doesn't, choose
**Add integration → Therabody SmartGoggles** while they're awake and pick them from the list.

The device is named `SmartGoggles` and the last four characters of its Bluetooth address, so its
entity ids look like `switch.smartgoggles_xxxx_session`.

## What you get

| Entity | What it is |
|---|---|
| `Session` switch | On starts a session with the session settings below, off stops it. A session started with the goggles' own button shows here too |
| `Session mode`, `Session heat`, `Session vibration` selects, `Session duration` | The settings the next session starts with: Smart Relax, Focus, Sleep or Custom; heat off, low 37 °C, medium 40 °C or high 43 °C; vibration off, low, high, wave or pulse; 1 to 30 minutes. Kept in Home Assistant and restored after a restart |
| `Battery`, `Charging` | The last reading is kept while they sleep |
| `Mode`, `Session running`, `Session elapsed` | What's running now |
| `Heat`, `Heat temperature`, `Heat level`, `Vibration`, `Vibration level` | What the goggles are doing now. These follow presses of the goggles' own heat and vibration buttons |
| `Heart rate` (bpm), `Heart rate variability` (RMSSD, ms) | While they're worn and Home Assistant is connected. See [Heart rate](#heart-rate) |
| `Awake` | On while the goggles advertise or are connected. Off means asleep or out of range, and nothing can reach them |
| `Worn` | On while the heart-rate sensor finds a pulse, held for 30 seconds after the last one. Unknown when nothing is listening for one |
| `Power button` event | Single, double, triple or more presses, while Home Assistant is connected. See [The power button](#the-power-button) |
| `Custom air` switches, `Custom air order`, `Custom inflate/hold/release time`, `Custom vibration motor` switches | The Custom routine. See [Routines of your own](#routines-of-your-own) |
| `Heart-rate monitor` switch (configuration) | On (default): stream heart rate whenever they're worn. Off: only during sessions |
| `Power button starts and stops sessions` switch (configuration) | On (default): one press starts or stops a session. Off: presses only fire the event |
| `Active air chamber`, `Error` (diagnostic) | Which chamber is working now, and the goggles' error code |

How often it talks to them: every 10 minutes while idle it connects, reads the status and lets go 20
seconds later. During a session it reads every 10 seconds and keeps the connection. While the
heart-rate monitor is streaming it reads every 30 seconds.

## Sessions

Turn on the `Session` switch to start one with the session settings, or call the action for full
control:

```yaml
action: therabody_goggles.start_session
target:
  entity_id: switch.smartgoggles_xxxx_session
data:
  mode: sleep        # smart_relax, focus, sleep or custom
  heat: low          # off, low, medium, high
  vibration: "off"   # off, low, high, wave, pulse
  duration: 20       # minutes, 1-30
```

Every field is optional. A field left out takes the value of its select or number.

A start is refused while a session is already running, however that one was started: stop it first.

The three modes differ in their air pattern, the way the goggles' own presets have them:

| Mode | Air chambers | Order | Seconds to inflate, hold and release |
|---|---|---|---|
| Smart Relax | temples and beside the nose | 1-2-3 | 5 each |
| Focus | all three | 3-2-1 | 4 each |
| Sleep | temples only | | 6 each |

**The air chambers:** 1 is at the temples, 2 over the eyes, 3 beside the nose.

### Routines of your own

The goggles take any air pattern, not only the three built in. The action takes these as well, and
each replaces that part of the mode's pattern:

| Field | Values |
|---|---|
| `air_chambers` | Any of 1, 2, 3 |
| `chamber_order` | `1-2-3`, `1-3-2`, `2-1-3`, `2-3-1`, `3-1-2` or `3-2-1` |
| `inflate_seconds`, `hold_seconds`, `release_seconds` | 2 to 10. The built-in patterns use 4 to 6; longer ones haven't been tried |
| `vibration_motors` | Any of 1, 2, 3, 4. The others stay still. Where each motor sits hasn't been mapped |

For example, temples only, slow, with no vibration:

```yaml
action: therabody_goggles.start_session
target:
  entity_id: switch.smartgoggles_xxxx_session
data:
  mode: custom
  heat: medium
  vibration: "off"
  duration: 15
  air_chambers: [1]
  inflate_seconds: 6
  hold_seconds: 8
  release_seconds: 6
```

The **Custom** session mode does the same from the dashboard: the `Custom air` switches, `Custom air
order`, the three time sliders and the four motor switches set it. It starts as temples only, the
gentlest pattern, since the chamber over the eyes presses on them. A Custom session runs as a Smart
Relax session, so that mode's light shows on the goggles.

## The power button

While Home Assistant is connected, the goggles don't act on a short press of their power button.
They report it, and leave it to Home Assistant. This integration then:

- fires the `Power button` event (`single_press`, `double_press`, `triple_press` or `multi_press`),
  for your own automations;
- if `Power button starts and stops sessions` is on, starts a session with the session settings on a
  single press, or stops the one running;
- on a double press, stops any session and lets go of the goggles for 10 minutes. With nothing
  connected, the next press switches them off as usual, or they go to sleep by themselves about 3
  minutes later.

So **while Home Assistant holds the connection, the power button can't switch the goggles off.** The
double press is the way out. A long press while connected does nothing.

The heat and vibration buttons always work on their own. During a session each press steps the heat
(37, 40, 43 °C, off) or the vibration (low, high, off), and Home Assistant follows: the next session
started from Home Assistant uses the changed setting too.

The goggles' lights follow what they're doing, so they match whatever Home Assistant starts. Nothing
drives them separately.

## Heart rate

With the `Heart-rate monitor` switch on, Home Assistant connects within seconds of the goggles
waking up off the charger and starts their heart-rate stream. A reading comes about every 1.2 seconds.
Heart rate shows about 5 seconds after they go on, HRV after about 30 seconds. `Worn` turns on with
the first pulse.

If it finds no pulse for 2 minutes and no session is running, the goggles are awake but not being
worn. It lets go and leaves them alone for 3 minutes, then 6, 12 and up to 30 if that keeps happening.
A pulse resets the wait. On the charger it doesn't stream at all.

With the monitor off, heart rate streams only during sessions.

**Streaming costs battery:** about 1 % every 5 minutes in one test, so a whole night worn would run
them flat. The automation below turns the monitor off once a session ends.

The heart-rate and HRV readings come from the goggles' optical sensor. They stay in your Home
Assistant, and they aren't medical measurements.

## Going to bed with them on

Take the goggles off the charger (that wakes them) or press their power button, and put them on.
With the monitor on, `Worn` turns on a few seconds later, and an automation can start a session:

```yaml
alias: Goggles at bedtime
triggers:
  - trigger: state
    entity_id: binary_sensor.smartgoggles_xxxx_worn
    to: "on"
conditions:
  - condition: time
    after: "21:00:00"
    before: "03:00:00"
actions:
  - action: therabody_goggles.start_session
    target:
      entity_id: switch.smartgoggles_xxxx_session
    data: {mode: sleep, heat: low, vibration: "off", duration: 20}
```

And one that saves the battery once the session ends, with another to turn the monitor back on in
the morning:

```yaml
alias: Goggles monitor off after the bedtime session
triggers:
  - trigger: state
    entity_id: binary_sensor.smartgoggles_xxxx_session_running
    from: "on"
    to: "off"
conditions:
  - condition: time
    after: "21:00:00"
    before: "06:00:00"
actions:
  - action: switch.turn_off
    target:
      entity_id: switch.smartgoggles_xxxx_heart_rate_monitor
```

With automations like these, you may want `Power button starts and stops sessions` off, and use the
`Power button` event to do something else, such as start or stop music.

## Limits

- **No remote wake.** Asleep, the goggles stop advertising and answer nothing. They wake when taken off
  the charger or when their power button is pressed. A start or stop sent while they sleep says so.
- **They go to sleep by themselves** a few minutes after leaving the charger, and about 3 minutes after
  the connection drops if left alone. Whether they'd sleep while still connected and worn isn't known.
- **Lost in the middle of a session, they show as unavailable, not off.** Out of range they may still be
  heating, so Home Assistant doesn't claim to know until it hears them again, or until 30 minutes are up,
  the longest a session can last. Whether a session carries on without the connection hasn't been seen.
- **A stop has to be confirmed.** If the goggles still report a session after a stop, or can't be read,
  the stop fails with an error. Take them off if you're not sure.
- **No session on the charger.** The goggles refuse to start one while charging. Home Assistant
  then says "they are charging. Unplug them first."
- **The power button doesn't switch them off while connected.** See [The power button](#the-power-button).
- **One command at a time.** The goggles drop a command that arrives right behind another. This
  integration waits for each answer before it sends the next. If you write your own client, do the
  same. See [the protocol](docs/protocol.md#pacing).
- **Heat and vibration can't be changed from Home Assistant during a session.** They're sent when a
  session starts. Mid-session changes haven't been tried; the goggles' own buttons do it.
- **The goggles' three button presets aren't written.** A routine of your own could be stored there for
  the button to run with no Home Assistant at all; not done.
- **Firmware updates are never sent.** Use the Therabody app for those, if you want them.
- **Only first-generation SmartGoggles have been tried.** The second generation advertises as
  `SmartGoggles(2nd Gen)` and may well speak the same protocol; untested.

## Safety

The goggles heat to 43 °C and press on the face, right by the eyes. This lets software start them.

- Start sessions only when someone wants one and is wearing them, or the goggles are in hand.
- Heat is capped at 43 °C, the goggles' own highest setting, and a session at 30 minutes.
- Air timings are limited to 2 to 10 seconds. Longer holds haven't been tried.
- Be careful with automations that start a session without anyone asking, and with the chamber over
  the eyes in a routine of your own.

## What has been seen

"Seen" means on a real pair, the one in the status box. "From a script" means sent from a computer
with the same frames this integration sends, not yet through Home Assistant.

| | Seen | How |
|---|---|---|
| Found by Home Assistant through an ESPHome proxy, and set up | Yes | |
| Battery, charging and status | Yes | |
| Starting and stopping a session | Yes | Smart Relax with heat and vibration, and air only |
| The Mode sensor during a session started from Home Assistant | Yes | |
| Focus and Sleep started from Home Assistant | No | Their built-in presets were read back from the goggles |
| Start refused while charging | Yes | From a script |
| Heart rate and HRV during a session | Yes | |
| Heart rate with no session (the monitor) | Yes | It reconnected by itself after one dropped connection |
| The monitor letting go when they're taken off | Yes | They then went to sleep about 3 minutes later |
| Power button presses reported while connected | Yes | From a script. The `Power button` event in Home Assistant: not yet |
| Heat and vibration buttons during a session | Yes | From a script. Home Assistant following them: not yet |
| Each air chamber on its own | Yes | From a script, each under all three modes |
| A Custom routine from Home Assistant | No | |
| Wave and pulse vibration | No | |
| A non-zero error code | No | |
| Losing them in the middle of a session, and a stop they don't confirm | No | Run against pretend goggles only |
| Second-generation goggles | No | |

## Report your goggles

If you have SmartGoggles, an [issue](https://github.com/tech2urdoor/ha-therabody-goggles/issues)
saying what worked and what didn't, with the firmware version from the device page, helps most. Turn
on debug logging for `custom_components.therabody_goggles` to see every frame sent and received.

## Docs and tests

- [The protocol](docs/protocol.md): the frames, the status layout, the pacing rule and the device's
  habits.
- `python tests/test_protocol.py` checks the frame building and parsing. It needs only Python, no
  Home Assistant and no goggles.
- `python tests/check_imports.py` imports every module against an installed Home Assistant.
- `bash tests/run.sh` sets the integration up in a throwaway Home Assistant against pretend goggles
  (`tests/fake_goggles.py`) and runs every test: adding them, polls, a dropped link, every entity,
  sessions, the power button and diagnostics. It needs [uv](https://docs.astral.sh/uv/), and no
  goggles or Bluetooth adapter. The pretend goggles copy what real ones were seen to do, and say
  where they guess.

## Interoperability and lawful use

This project is not affiliated with, endorsed by, or supported by Therabody. Their name and the
product's name are used only to say which device this works with. No code, text or artwork of
theirs is included, and none is needed to run it. The protocol was worked out so that goggles their
owners have bought can work with Home Assistant, which is the kind of interoperability work the law
allows in many places. Use it with goggles you own or are allowed to use. It doesn't change the
goggles' firmware and doesn't get round any protection.

It's offered as is, under the [MIT licence](LICENSE), with no warranty. It sends commands to a
heated device worn on the face, which could affect the device or its warranty.
