"""Constants for Therabody SmartGoggles."""
from datetime import timedelta

DOMAIN = "therabody_goggles"
MANUFACTURER = "Therabody"

WRITE_UUID = "0000ffe2-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"

IDLE_INTERVAL = timedelta(minutes=10)
RUNNING_INTERVAL = timedelta(seconds=10)
IDLE_DISCONNECT_SECONDS = 20

# Heart-rate monitor: hold the link and stream while the goggles are awake and find a pulse.
MONITOR_CHECK_INTERVAL = timedelta(seconds=30)  # status read while monitoring, which also catches button-started sessions
MONITOR_NO_PULSE_SECONDS = 120  # no pulse this long (and no session) -> let go: they're awake but not being worn
MONITOR_COOLDOWN_SECONDS = 180  # then wait this long before trying again, so goggles awake on a desk aren't held open
MONITOR_COOLDOWN_MAX_SECONDS = 1800  # the cooldown doubles each time in a row they're let go with no pulse, up to this
MONITOR_RETRY_SECONDS = 30  # after a failed connect, before an advert may trigger another
MONITOR_KICK_SECONDS = 5  # adverts come ~10 a second: act on at most one per this many seconds
MONITOR_KEY = "heart_rate_monitor"
POWER_BUTTON_KEY = "power_button_session"
BUTTON_SETTLE_SECONDS = 0.8  # after the last press, before acting (the count rises 1 -> 2 on a double press)
STOP_SETTLE_SECONDS = 1  # a session still running right after a stop is read once more this much later
LET_GO_SECONDS = 600  # a double press leaves them alone this long, so the button can switch them off
PRESENCE_CHECK_INTERVAL = timedelta(seconds=15)  # HA passes on only adverts that change, so also look at the last one heard
PRESENCE_FRESH_SECONDS = 20  # an advert this recent means the goggles are awake
WORN_HOLD_SECONDS = 30  # Worn stays on this long after the last pulse, so a missed reading doesn't flap it

# Session choices: the heat and vibration levels the goggles' own buttons step through.
MODES = ["smart_relax", "focus", "sleep", "custom"]
HEAT_LEVELS = {"off": 0, "low": 37, "medium": 40, "high": 43}
VIBRATION_LEVELS = {"off": 0, "low": 50, "high": 90, "wave": 255, "pulse": 254}
DURATION_MIN, DURATION_MAX, DURATION_DEFAULT = 1, 30, 15  # minutes. No session lasts longer than the 30

# The Custom routine's own settings (chamber 1 temples, 2 over the eyes, 3 beside the nose).
# They start as temples only, the gentlest pattern, since the chamber over the eyes presses on them.
CUSTOM_CHAMBERS = ["custom_chamber_1", "custom_chamber_2", "custom_chamber_3"]
CUSTOM_MOTORS = ["custom_motor_1", "custom_motor_2", "custom_motor_3", "custom_motor_4"]
CUSTOM_TIMES = ["custom_inflate", "custom_hold", "custom_release"]
CUSTOM_SECONDS_MIN, CUSTOM_SECONDS_MAX = 2, 10

DEFAULT_SETTINGS = {"mode": "smart_relax", "heat": "low", "vibration": "low", "duration": DURATION_DEFAULT,
                    MONITOR_KEY: True, POWER_BUTTON_KEY: True,
                    "custom_chamber_1": True, "custom_chamber_2": False, "custom_chamber_3": False,
                    "custom_order": "1-2-3", "custom_inflate": 5, "custom_hold": 5, "custom_release": 5,
                    "custom_motor_1": True, "custom_motor_2": True, "custom_motor_3": True, "custom_motor_4": True}
