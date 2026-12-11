"""
Things Osiris can do by itself, without asking Claude:
time and date, opening apps, web searches, timers and reminders,
volume / brightness / music / lock screen, weather and news.

Each skill looks at what you said and either handles it (returning the
sentence Osiris should say) or returns None so the next skill can try.
"""

import json
import re
import subprocess
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

# Filled in by osiris.py
SETTINGS = {
    "location": None,          # e.g. "London". None = work it out from your internet connection.
    "temperature_unit": None,  # "celsius" or "fahrenheit". None = fahrenheit in the US, celsius elsewhere.
    "alert": print,            # function Osiris calls when a timer or reminder goes off
}

REMINDERS_FILE = Path.home() / ".osiris_reminders.json"


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def osascript(script):
    return run(["osascript", "-e", script])


# ---------------------------------------------------------------------------
# Understanding spoken numbers and times ("twenty five minutes", "at six thirty pm")
# ---------------------------------------------------------------------------

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_UNITS.update({"a": 1, "an": 1, "oh": 0})
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
         "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def read_number(words, i):
    """Read a number starting at words[i]. Returns (number, next index) or (None, i)."""
    if i >= len(words):
        return None, i
    w = words[i]
    if re.fullmatch(r"\d+(\.\d+)?", w):
        return float(w) if "." in w else int(w), i + 1
    total, j, found = 0, i, False
    if j < len(words) and words[j] in _TENS:
        total += _TENS[words[j]]
        j += 1
        found = True
        if j < len(words) and words[j] in _UNITS and words[j] not in ("a", "an", "oh") and _UNITS[words[j]] < 10:
            total += _UNITS[words[j]]
            j += 1
    elif words[j] in _UNITS:
        total += _UNITS[words[j]]
        j += 1
        found = True
    if found and j < len(words) and words[j] == "hundred":
        total *= 100
        j += 1
        if j < len(words) and words[j] == "and":
            j += 1
        more, k = read_number(words, j)
        if more is not None:
            total += more
            j = k
    return (total, j) if found else (None, i)


_UNIT_SECONDS = {"second": 1, "seconds": 1, "sec": 1, "secs": 1,
                 "minute": 60, "minutes": 60, "min": 60, "mins": 60,
                 "hour": 3600, "hours": 3600}


def parse_duration(text):
    """'five minutes', 'an hour and a half', 'half an hour', '1 hour 20 minutes' -> seconds."""
    words = text.lower().replace("-", " ").split()
    total, i, found = 0, 0, False
    while i < len(words):
        if words[i] == "half" and i + 2 < len(words) and words[i + 1] in ("a", "an") and words[i + 2] in _UNIT_SECONDS:
            total += _UNIT_SECONDS[words[i + 2]] / 2
            i += 3
            found = True
            continue
        n, j = read_number(words, i)
        if n is not None and j < len(words) and words[j] in _UNIT_SECONDS:
            unit = _UNIT_SECONDS[words[j]]
            total += n * unit
            j += 1
            if words[j:j + 3] == ["and", "a", "half"]:
                total += unit / 2
                j += 3
            i = j
            found = True
            continue
        i += 1
    return int(total) if found and total > 0 else None


def parse_clock_time(text, now=None):
    """'six thirty pm', '7 am', 'noon', 'quarter past five' -> the next datetime it happens."""
    now = now or datetime.now()
    t = text.lower().replace("p.m.", "pm").replace("a.m.", "am")
    t = re.sub(r"\bp m\b", "pm", t)
    t = re.sub(r"\ba m\b", "am", t)
    t = t.replace("o'clock", "").replace("oclock", "")
    words = t.split()
    if "noon" in words or "midday" in words:
        hour, minute, half = 12, 0, "pm"
    elif "midnight" in words:
        hour, minute, half = 0, 0, "am"
    else:
        m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", t)
        minute, half = 0, None
        if m:
            hour, minute = int(m.group(1)), int(m.group(2))
        else:
            hour = None
            for i in range(len(words)):
                offset = None
                if words[i] == "quarter" and i + 1 < len(words) and words[i + 1] in ("past", "to"):
                    offset, i2 = (15 if words[i + 1] == "past" else -15), i + 2
                elif words[i] == "half" and i + 1 < len(words) and words[i + 1] == "past":
                    offset, i2 = 30, i + 2
                if offset is not None:
                    h, _ = read_number(words, i2)
                    if h is not None and 0 < h <= 12:
                        hour, minute = (h, offset) if offset > 0 else (h - 1 or 12, 60 + offset)
                        break
                if words[i] in ("a", "an", "oh", "half", "quarter"):
                    continue
                h, j = read_number(words, i)
                if h is not None and 0 <= h <= 23 and not (j < len(words) and words[j] in _UNIT_SECONDS):
                    hour = h
                    mm, k = read_number(words, j)
                    if mm is not None and words[j] == "oh":
                        mm2, k2 = read_number(words, k)
                        mm, k = (mm2, k2) if mm2 is not None else (mm, k)
                    if mm is not None and 0 <= mm < 60:
                        minute = mm
                    break
        if hour is None:
            return None
        if re.search(r"\bpm\b|\bevening\b|\btonight\b|\bafternoon\b|\bnight\b", t):
            half = "pm"
        elif re.search(r"\bam\b|\bmorning\b", t):
            half = "am"
    if half == "pm" and hour < 12:
        hour += 12
    if half == "am" and hour == 12:
        hour = 0
    candidates = [hour] if half or hour > 12 else [hour, (hour + 12) % 24]
    best = None
    for h in candidates:
        when = now.replace(hour=h, minute=minute, second=0, microsecond=0)
        if when <= now:
            when += timedelta(days=1)
        if "tomorrow" in words and when.date() == now.date():
            when += timedelta(days=1)
        if best is None or when < best:
            best = when
    return best


def say_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if s and not h:
        parts.append(f"{s} second{'s' if s != 1 else ''}")
    return " and ".join(parts) or "0 seconds"


def say_clock(when):
    day = ""
    if when.date() == (datetime.now() + timedelta(days=1)).date():
        day = " tomorrow"
    elif when.date() != datetime.now().date():
        day = when.strftime(" on %A")
    return when.strftime("%-I:%M %p").replace(":00 ", " ") + day


# ---------------------------------------------------------------------------
# Timers and reminders
# ---------------------------------------------------------------------------

class Reminders:
    """Keeps timers and reminders, saves them to a file, and fires them on time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.items = []  # {"when": unix time, "text": what to say, "kind": "timer" | "reminder"}
        try:
            saved = json.loads(REMINDERS_FILE.read_text())
            now = time.time()
            for item in saved:
                if item["when"] > now - 3600:  # missed by less than an hour? still tell you
                    self.items.append(item)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        threading.Thread(target=self._loop, daemon=True).start()

    def _save(self):
        try:
            REMINDERS_FILE.write_text(json.dumps(self.items))
        except OSError:
            pass

    def add(self, when, text, kind):
        with self.lock:
            self.items.append({"when": when, "text": text, "kind": kind})
            self.items.sort(key=lambda x: x["when"])
            self._save()

    def cancel(self, kind=None):
        with self.lock:
            before = len(self.items)
            self.items = [x for x in self.items if kind and x["kind"] != kind]
            self._save()
            return before - len(self.items)

    def upcoming(self):
        with self.lock:
            return list(self.items)

    def _loop(self):
        while True:
            time.sleep(1)
            now = time.time()
            due = []
            with self.lock:
                for item in list(self.items):
                    if item["when"] <= now:
                        due.append(item)
                        self.items.remove(item)
                if due:
                    self._save()
            for item in due:
                SETTINGS["alert"](item["text"])


reminders = None


def _reminder_skill(t):
    global reminders
    if reminders is None:
        reminders = Reminders()

    # Cancelling
    m = re.search(r"\b(cancel|stop|delete|clear|remove)\b.*\b(timers?|reminders?|alarms?)\b", t)
    if m:
        kind = "timer" if "timer" in m.group(2) or "alarm" in m.group(2) else "reminder"
        n = reminders.cancel(kind if not re.search(r"\ball\b|\beverything\b", t) else None)
        if n == 0:
            return f"You don't have any {kind}s."
        return f"Cancelled {n} {kind if n == 1 else kind + 's'}."

    # Listing
    if re.search(r"\b(what|which|any|list|how (long|much time))\b.*\b(timers?|reminders?)\b", t) \
            or re.search(r"\bhow (long|much time) (is )?left\b", t):
        items = reminders.upcoming()
        if not items:
            return "You don't have any timers or reminders."
        bits = []
        for x in items[:4]:
            left = x["when"] - time.time()
            if x["kind"] == "timer":
                bits.append(f"a timer with {say_duration(left)} left")
            else:
                bits.append(f"a reminder to {x['text'].removeprefix('Reminder: ').rstrip('.')} at {say_clock(datetime.fromtimestamp(x['when']))}")
        return "You have " + ", ".join(bits) + "."

    # Timers: "set a timer for five minutes", "timer ten minutes", "wake me up in 20 minutes"
    if re.search(r"\btimer\b|\bcount ?down\b|\b(wake|alert) me (up )?in\b", t):
        secs = parse_duration(t)
        if not secs:
            return "How long should the timer be? Try saying, set a timer for five minutes."
        reminders.add(time.time() + secs, f"Time's up! Your timer for {say_duration(secs)} is done.", "timer")
        return f"Okay, {say_duration(secs)}, starting now."

    # Alarms: "set an alarm for seven am", "wake me up at six thirty"
    if re.search(r"\balarm\b|\bwake me (up )?at\b", t):
        when = parse_clock_time(t)
        if not when:
            return "What time should I set the alarm for?"
        reminders.add(when.timestamp(), "Good morning! It's time to wake up." if when.hour < 11 else "This is your alarm.", "timer")
        return f"Alarm set for {say_clock(when)}. Keep your Mac awake and Osiris running for it to ring."

    # Reminders: "remind me to call mum in 10 minutes", "remind me at 5 pm to take the bins out"
    if re.search(r"\bremind me\b", t):
        rest = t.split("remind me", 1)[1].strip()
        task = None
        m = re.search(r"\b(?:to|that|about)\b\s+(.+?)(?=\s+\b(?:in|at|tomorrow|tonight)\b\s+\S|$)", rest)
        if m:
            task = m.group(1).strip()
        when = None
        timing = re.search(r"\bin\s+(.+?)(?=\s+\b(?:to|that|about)\b|$)", rest)
        secs = parse_duration(timing.group(1)) if timing else None
        if secs:
            when = datetime.now() + timedelta(seconds=secs)
        else:
            at = re.search(r"\b(?:at|tomorrow|tonight)\b\s*(.+?)(?=\s+\b(?:to|that|about)\b\s|$)", rest)
            if at:
                when = parse_clock_time(at.group(0))
        if not task:
            task = re.sub(r"\b(in|at)\b.*$", "", rest).strip() or "do the thing you asked about"
        if not when:
            return "When should I remind you? Try, remind me to call mum in ten minutes."
        task = re.sub(r"\bmy\b", "your", task)
        task = re.sub(r"\bi\b", "you", task)
        reminders.add(when.timestamp(), f"Reminder: {task}.", "reminder")
        when_said = f"in {say_duration((when - datetime.now()).total_seconds() + 1)}" if secs else f"at {say_clock(when)}"
        return f"Okay, I'll remind you to {task} {when_said}."
    return None


# ---------------------------------------------------------------------------
# Controlling the Mac
# ---------------------------------------------------------------------------

def _get_volume():
    out = osascript("output volume of (get volume settings)").stdout.strip()
    return int(out) if out.isdigit() else 50


def _set_volume(v):
    v = max(0, min(100, int(v)))
    osascript(f"set volume output volume {v}")
    return v


def _music_app():
    """Spotify if it's open, otherwise Apple Music."""
    for app in ("Spotify", "Music"):
        if osascript(f'application "{app}" is running').stdout.strip() == "true":
            return app
    return "Spotify" if Path("/Applications/Spotify.app").exists() else "Music"


def _mac_skill(t):
    # Volume
    if re.search(r"\b(unmute|un mute)\b", t):
        osascript("set volume without output muted")
        return "Sound is back on."
    if re.fullmatch(r"(please )?(mute|be quiet|silence)( (the )?(sound|volume|mac|computer))?( please)?", t):
        osascript("set volume with output muted")
        return ""  # nothing to say, it's muted
    if re.search(r"\b(volume|sound)\b", t) or re.search(r"\b(louder|quieter|softer)\b", t):
        words = t.split()
        num = None
        for i in range(len(words)):
            n, _ = read_number(words, i)
            if n is not None and words[i] not in ("a", "an", "oh"):
                num = n
        if num is not None and re.search(r"\b(set|to|at|make)\b", t):
            v = _set_volume(num * 10 if num <= 10 and "percent" not in t else num)
            return f"Volume set to {v} percent."
        if re.search(r"\b(up|louder|raise|increase|higher)\b", t):
            v = _set_volume(_get_volume() + 15)
            return f"Volume up to {v} percent."
        if re.search(r"\b(down|quieter|softer|lower|decrease|reduce)\b", t):
            v = _set_volume(_get_volume() - 15)
            return f"Volume down to {v} percent."
        if re.search(r"\b(max|maximum|full)\b", t):
            _set_volume(100)
            return "Volume at maximum."
        if re.search(r"\bwhat\b", t):
            return f"The volume is at {_get_volume()} percent."

    # Brightness (presses the brightness keys; needs Accessibility permission)
    if re.search(r"\b(brightness|brighter|dimmer|dim the screen|darker)\b", t):
        up = re.search(r"\b(up|brighter|raise|increase|higher|max|full)\b", t)
        down = re.search(r"\b(down|dimmer|dim|darker|lower|decrease|reduce)\b", t)
        if not (up or down):
            return "Do you want the screen brighter or dimmer?"
        presses = 16 if re.search(r"\b(max|full|all the way)\b", t) else 3
        code = 144 if up else 145
        r = osascript(f'tell application "System Events" to repeat {presses} times\nkey code {code}\nend repeat')
        if r.returncode != 0:
            return ("I need permission to change the brightness. Open System Settings, Privacy and Security, "
                    "Accessibility, and turn on Osiris or Terminal.")
        return "Brighter." if up else "Dimmer."

    # Lock screen
    if re.search(r"\block\b.*\b(screen|computer|mac|laptop)\b|^lock$", t):
        r = osascript('tell application "System Events" to keystroke "q" using {control down, command down}')
        if r.returncode != 0:
            run(["pmset", "displaysleepnow"])
        return ""

    # Sleep display
    if re.search(r"\b(turn off|sleep)\b.*\b(screen|display)\b", t):
        run(["pmset", "displaysleepnow"])
        return ""

    # Music
    m = re.fullmatch(r"(?:please )?play (.+?) on spotify", t)
    if m:
        run(["open", "spotify:search:" + urllib.parse.quote(m.group(1))])
        return f"Searching Spotify for {m.group(1)}. Press play on the one you want."
    if re.fullmatch(r"(?:please )?(pause|stop|resume|play|continue|unpause)( (the )?(music|song|spotify|playback|it))?( please)?", t) \
            or re.fullmatch(r"(?:please )?play (some )?music", t):
        app = _music_app()
        action = "pause" if re.search(r"\b(pause|stop)\b", t) else "play"
        r = osascript(f'tell application "{app}" to {action}')
        if r.returncode != 0:
            return f"I couldn't control {app}. Is it installed?"
        return ""
    if re.search(r"\b(next|skip)\b.*\b(song|track|one)\b|^(next|skip)( it| this)?$", t):
        osascript(f'tell application "{_music_app()}" to next track')
        return ""
    if re.search(r"\b(previous|last|go back)\b.*\b(song|track)\b", t):
        osascript(f'tell application "{_music_app()}" to previous track')
        return ""
    if re.search(r"\bwhat('s| is| song is)? (this song|playing)\b|\bwhat song\b", t):
        app = _music_app()
        r = osascript(f'tell application "{app}" to (name of current track) & " by " & (artist of current track)')
        if r.returncode == 0 and r.stdout.strip():
            return f"This is {r.stdout.strip()}."
        return "Nothing seems to be playing."
    return None


# ---------------------------------------------------------------------------
# Weather and news (free services, no keys needed)
# ---------------------------------------------------------------------------

_place_cache = {}


def _http_get(url, timeout=8):
    import httpx
    r = httpx.get(url, timeout=timeout, follow_redirects=True,
                  headers={"User-Agent": "Osiris-voice-assistant/1.0"})
    r.raise_for_status()
    return r


def find_place(name=None):
    """Returns {"name", "lat", "lon", "country"} for a city name, or for where you are."""
    key = (name or "").lower()
    if key in _place_cache:
        return _place_cache[key]
    place = None
    if name:
        data = _http_get("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name="
                         + urllib.parse.quote(name)).json()
        if data.get("results"):
            r = data["results"][0]
            place = {"name": r["name"], "lat": r["latitude"], "lon": r["longitude"],
                     "country": r.get("country_code", "")}
    else:
        try:
            d = _http_get("https://ipapi.co/json/").json()
            place = {"name": d["city"], "lat": d["latitude"], "lon": d["longitude"], "country": d["country_code"]}
        except Exception:
            d = _http_get("https://ipwho.is/").json()
            place = {"name": d["city"], "lat": d["latitude"], "lon": d["longitude"], "country": d["country_code"]}
    if place:
        _place_cache[key] = place
    return place


_WEATHER_WORDS = {
    0: "clear skies", 1: "mostly clear skies", 2: "partly cloudy skies", 3: "cloudy skies",
    45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
    77: "snow grains", 80: "light showers", 81: "showers", 82: "heavy showers",
    85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms", 96: "thunderstorms with hail",
    99: "thunderstorms with hail",
}


def describe_weather(data, place, which="today", unit_word="degrees"):
    cur, daily = data["current"], data["daily"]
    i = 1 if which == "tomorrow" else 0
    hi, lo = round(daily["temperature_2m_max"][i]), round(daily["temperature_2m_min"][i])
    rain = daily["precipitation_probability_max"][i]
    sky = _WEATHER_WORDS.get(daily["weather_code"][i], "mixed weather")
    rain_bit = f" There's a {rain} percent chance of rain." if rain is not None and rain >= 20 else ""
    if which == "tomorrow":
        return f"Tomorrow in {place['name']}: {sky}, a high of {hi} and a low of {lo} {unit_word}.{rain_bit}"
    now_sky = _WEATHER_WORDS.get(cur["weather_code"], "mixed weather")
    return (f"Right now in {place['name']} it's {round(cur['temperature_2m'])} {unit_word} with {now_sky}. "
            f"Today's high is {hi} and the low is {lo}.{rain_bit}")


_last_skill = None


def _weather_skill(t):
    # Follow-ups like "what about tomorrow?" or "and in Paris?" right after a weather answer.
    if _last_skill == "_weather_skill" and re.fullmatch(r"(and |what |how )?(about )?(for )?(tomorrow|today|in .+)", t):
        t = "weather " + t
    if not re.search(r"\b(weather|temperature|forecast|rain|raining|snow|snowing|umbrella|hot|cold|warm|sunny)\b", t):
        return None
    if re.search(r"\b(hot|cold|warm|sunny)\b", t) and not re.search(r"\b(is it|will it|outside|today|tomorrow|weather)\b", t):
        return None
    m = re.search(r"\b(?:in|for|at)\s+([a-z][a-z .'-]+?)(?:\s+(?:today|tomorrow|tonight|now|right now|this week))?$", t)
    city = m.group(1).strip() if m and m.group(1) not in ("the morning", "the evening", "the afternoon") else None
    try:
        place = find_place(city or SETTINGS["location"])
        if not place:
            return f"I couldn't find a place called {city}."
        unit = SETTINGS["temperature_unit"] or ("fahrenheit" if place["country"] == "US" else "celsius")
        data = _http_get(
            "https://api.open-meteo.com/v1/forecast?"
            f"latitude={place['lat']}&longitude={place['lon']}&timezone=auto&forecast_days=2"
            "&current=temperature_2m,weather_code"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            f"&temperature_unit={unit}").json()
    except Exception:
        return "I couldn't get the weather right now. Are you connected to the internet?"
    which = "tomorrow" if "tomorrow" in t else "today"
    if re.search(r"\b(rain|raining|umbrella|snow|snowing)\b", t):
        i = 1 if which == "tomorrow" else 0
        chance = data["daily"]["precipitation_probability_max"][i] or 0
        when = "tomorrow" if i else "today"
        if chance >= 50:
            return f"Yes, there's a {chance} percent chance of rain in {place['name']} {when}. Take an umbrella."
        if chance >= 20:
            return f"Maybe. There's a {chance} percent chance of rain in {place['name']} {when}."
        return f"Probably not. Only a {chance} percent chance of rain in {place['name']} {when}."
    return describe_weather(data, place, which, "degrees")


def parse_headlines(xml_text, limit=5):
    root = ET.fromstring(xml_text)
    titles = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        title = re.sub(r"\s+-\s+[^-]+$", "", title)  # drop " - BBC News" etc.
        if title and title not in titles:
            titles.append(title)
        if len(titles) >= limit:
            break
    return titles


def _news_skill(t):
    if not re.search(r"\b(news|headlines)\b", t):
        return None
    m = re.search(r"\b(?:news|headlines)\s+(?:about|on|for|from)\s+(.+)$", t)
    topic = m.group(1).strip() if m else None
    try:
        country = (find_place(SETTINGS["location"]) or {}).get("country") or "US"
    except Exception:
        country = "US"
    country = country.upper()
    lang = f"hl=en-{country}&gl={country}&ceid={country}:en"
    url = (f"https://news.google.com/rss/search?q={urllib.parse.quote(topic)}&{lang}" if topic
           else f"https://news.google.com/rss?{lang}")
    try:
        titles = parse_headlines(_http_get(url).text)
    except Exception:
        return "I couldn't get the news right now. Are you connected to the internet?"
    if not titles:
        return f"I couldn't find any news about {topic}." if topic else "I couldn't find any news."
    intro = f"Here's the latest on {topic}. " if topic else "Here are today's top headlines. "
    return intro + " ... ".join(t.rstrip(".") + "." for t in titles)


# ---------------------------------------------------------------------------
# The simple stuff
# ---------------------------------------------------------------------------

def _basic_skill(t):
    if re.fullmatch(r"(oh )?(never mind|nevermind|cancel|nothing|go away|goodbye|bye|stop|thanks|thank you)", t):
        return "Okay."

    if re.search(r"\bwhat('s| is)? (the )?time\b|\bwhat time is it\b", t):
        return datetime.now().strftime("It's %-I:%M %p.")

    if re.search(r"\b(what('s| is)? (the |today's )?date|what day is (it|today))\b", t):
        return datetime.now().strftime("Today is %A, %B %-d.")

    m = re.match(r"^(?:please )?(?:open|launch|start)\s+(?:up\s+)?(?:the\s+)?(.+?)(?:\s+app)?$", t)
    if m:
        app = m.group(1).strip()
        result = run(["open", "-a", app])
        if result.returncode == 0:
            return f"Opening {app}."
        return f"I couldn't find an app called {app}."

    m = re.match(r"^(?:search|google|look up)(?: the web)?(?: for)?\s+(.+)$", t)
    if m:
        query = m.group(1)
        run(["open", "https://www.google.com/search?q=" + urllib.parse.quote(query)])
        return f"Here's what I found for {query}."

    m = re.match(r"^(?:play)\s+(.+?)(?: on youtube)?$", t)
    if m:
        query = m.group(1)
        run(["open", "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)])
        return f"Searching YouTube for {query}."

    if re.search(r"\b(who|what) are you\b|\byour name\b", t):
        return "I'm Osiris, your Mac's voice assistant."
    return None


SKILLS = [_reminder_skill, _mac_skill, _weather_skill, _news_skill, _basic_skill]


# ---------------------------------------------------------------------------
# Your own commands (from settings.toml) and add-ons (from the my_skills folder)
# ---------------------------------------------------------------------------

custom_commands = []
addons = []
addon_problems = []


def _normalise(text):
    return re.sub(r"[^\w\s']", " ", text.lower()).split()


def load_custom(commands, addon_folder):
    """Called once at start-up with the [[commands]] from settings.toml."""
    import importlib.util
    custom_commands.clear()
    for c in commands or []:
        phrases = [_normalise(p) for p in c.get("phrases", []) if p.strip()]
        if phrases:
            custom_commands.append((phrases, c))
    addons.clear()
    for path in sorted(Path(addon_folder).glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"my_skills.{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if hasattr(module, "handle"):
                addons.append(module)
        except Exception as e:
            addon_problems.append(f"The add-on {path.name} has a problem: {e}")


def _contains(words, phrase):
    n = len(phrase)
    return any(words[i:i + n] == phrase for i in range(len(words) - n + 1))


def _custom_skill(text):
    words = _normalise(text)
    for phrases, c in custom_commands:
        if any(_contains(words, p) for p in phrases):
            if c.get("app"):
                run(["open", "-a", c["app"]])
            if c.get("open"):
                run(["open", c["open"]])
            if c.get("run"):
                subprocess.Popen(c["run"], shell=True)
            return c.get("reply", "")
    return None


def _addon_skill(text):
    for module in addons:
        try:
            reply = module.handle(text)
        except Exception as e:
            return f"The add-on {module.__name__.split('.')[-1]} ran into a problem: {e}"
        if reply is not None:
            return str(reply)
    return None


def handle(text):
    """Return what Osiris should say ("" = do it quietly), or None if the AI should answer."""
    global _last_skill
    for skill in (_custom_skill, _addon_skill):
        reply = skill(text)
        if reply is not None:
            _last_skill = None
            return reply
    t = re.sub(r"[?!.,]", "", text.lower()).strip()
    for skill in SKILLS:
        reply = skill(t)
        if reply is not None:
            _last_skill = skill.__name__
            return reply
    _last_skill = None
    return None
