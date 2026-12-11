"""
Osiris - a little voice assistant for your Mac.

Say "Osiris" and a small window pops up in the corner of your screen.
Then ask something, like:
    "What time is it?"
    "Open Safari"
    "Search for chocolate cake recipes"
    "Why is the sky blue?"   (answered by Claude, if you added an API key)

You can also type into the box in the window instead of talking.

How it works, in short:
  * Your microphone is listened to by Vosk, a free speech recognizer that runs
    entirely on your Mac (no audio is sent to the internet).
  * When it hears "Osiris", the window appears and Osiris waits for your request.
  * Simple things (time, date, opening apps, web searches) are handled right here.
  * Anything else is sent as text to Claude, and the answer is spoken with the
    Mac's built-in "say" voice.
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path

import skills

# ---------------------------------------------------------------------------
# Settings you can change
# ---------------------------------------------------------------------------

# Words that wake Osiris up. The speech recognizer doesn't always spell
# "Osiris" right, so a few sound-alikes are included. If Osiris wakes up by
# accident too often, remove some. If it doesn't hear you, add what the window
# shows when you say its name.
WAKE_WORDS = [
    "osiris", "o siris", "oh siris", "o'siris", "osirus", "o sirius",
    "oh siri is", "o siri is", "a siris", "siris", "cyrus", "osiri",
]

THEME = "atom"           # how the window looks: "atom", "orb", "light" or "gold"
FRAMELESS = True         # False puts back the normal title bar (try it if typing in the window doesn't work)
VOICE = None             # e.g. "Ava (Premium)" or "Daniel". None = the nicest English voice on your Mac.
HIDE_AFTER_SECONDS = 8   # how long the window stays after Osiris answers
LISTEN_SECONDS = 8       # how long Osiris waits for your request after you say its name
CLAUDE_MODEL = "claude-opus-5-5"
FOLLOW_UP_SECONDS = 6    # after answering, Osiris listens this long for a follow-up (no "Osiris" needed). 0 = off
FORGET_AFTER_MINUTES = 30  # Osiris forgets the conversation after this many quiet minutes
LOCATION = None          # your town for weather and news, e.g. "London". None = worked out from your internet connection
TEMPERATURE_UNIT = None  # "celsius" or "fahrenheit". None = fahrenheit in the US, celsius elsewhere

SYSTEM_PROMPT = (
    "You are Osiris, a friendly voice assistant running on the user's MacBook. "
    "Your replies are read aloud by a text-to-speech voice, so answer in one to "
    "three short, natural sentences. Never use markdown, bullet points, emoji, "
    "code blocks or URLs. Your input comes from speech recognition, so if a "
    "word looks wrong, guess what was meant from context."
)

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Talking
# ---------------------------------------------------------------------------

speaking = threading.Event()  # set while Osiris is talking, so it doesn't hear itself
follow_up = threading.Event()  # set when Osiris should listen for a follow-up without its name
_speech_lock = threading.Lock()


def pick_voice():
    """Choose the best-sounding English voice installed on this Mac."""
    if VOICE:
        return VOICE
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    except OSError:
        return None
    voices = []
    for line in out.splitlines():
        m = re.match(r"^(.+?)\s+(en[_-]\w+)\s+#", line)
        if m:
            voices.append(m.group(1).strip())
    for quality in ("(Premium)", "(Enhanced)"):
        for v in voices:
            if quality in v:
                return v
    for nice in ("Samantha", "Daniel", "Karen", "Moira"):
        if nice in voices:
            return nice
    return None


_voice = None


def speak(text):
    """Say text out loud with the Mac's built-in voice (blocks until done)."""
    with _speech_lock:
        _speak(text)


def _speak(text):
    speaking.set()
    try:
        global _voice
        if _voice is None:
            _voice = pick_voice() or ""
        cmd = ["say"]
        if _voice:
            cmd += ["-v", _voice]
        subprocess.run(cmd + [text], check=False)
    finally:
        time.sleep(0.3)
        speaking.clear()


def chime(sound="Tink"):
    subprocess.Popen(["afplay", f"/System/Library/Sounds/{sound}.aiff"])


# ---------------------------------------------------------------------------
# Claude
# ---------------------------------------------------------------------------

def load_api_key():
    """Read the Anthropic API key from the environment or the .env file."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"].strip()
    env_file = HERE / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("ANTHROPIC_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


class Brain:
    """Keeps a short conversation going with Claude."""

    def __init__(self):
        self.client = None
        self.messages = []
        self.last_used = 0.0
        key = load_api_key()
        if key:
            import anthropic
            self.client = anthropic.Anthropic(api_key=key)

    def _maybe_forget(self):
        """Start a fresh conversation after a quiet spell, or when it gets very long."""
        if time.time() - self.last_used > FORGET_AFTER_MINUTES * 60 or len(self.messages) > 60:
            self.messages = []
        self.last_used = time.time()

    def remember(self, text, reply):
        """Note things Osiris did by itself, so follow-up questions to Claude make sense."""
        if not self.client or not reply:
            return
        self._maybe_forget()
        if self.messages and self.messages[-1]["role"] == "user":
            return
        self.messages.append({"role": "user", "content": text})
        self.messages.append({"role": "assistant", "content": reply})

    def ask(self, text):
        if not self.client:
            return ("I can only do simple things right now, like telling the time "
                    "or opening apps. Add a Claude API key to make me smarter.")
        import anthropic

        self._maybe_forget()
        # Tell Claude the time with each question (the system prompt stays the same).
        stamp = datetime.now().strftime("%A %-d %B %Y, %-I:%M %p")
        self.messages.append({"role": "user", "content": f"[{stamp}] {text}"})
        try:
            response = self.client.beta.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=2000,
                system=SYSTEM_PROMPT,
                messages=self.messages,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError:
            self.messages.pop()
            return "My Claude API key doesn't seem to work. Please check the key in the dot env file."
        except anthropic.RateLimitError:
            self.messages.pop()
            return "Claude is busy right now. Please try again in a moment."
        except anthropic.APIStatusError as e:
            self.messages.pop()
            if "credit" in str(e).lower() or "billing" in str(e).lower():
                return "Your Claude account is out of credit. You can add some at console dot anthropic dot com."
            return "Claude had a problem answering that. Please try again."
        except anthropic.APIConnectionError:
            self.messages.pop()
            return "I can't reach the internet right now."

        if response.stop_reason == "refusal":
            self.messages = []
            return "Sorry, I can't help with that one."

        # Keep the full reply in the history so the conversation can continue.
        self.messages.append({"role": "assistant", "content": response.content})
        answer = " ".join(b.text for b in response.content if b.type == "text").strip()
        return answer or "Hmm, I don't have an answer for that."


# ---------------------------------------------------------------------------
# Wake word
# ---------------------------------------------------------------------------

def find_wake_word(text):
    """If the text contains the wake word, return the words after it. Else None."""
    t = " " + text.lower() + " "
    best = None
    for w in WAKE_WORDS:
        i = t.find(" " + w + " ")
        if i != -1 and (best is None or i < best[0]):
            best = (i, i + len(w) + 2)
    if best is None:
        return None
    return t[best[1]:].strip()


# ---------------------------------------------------------------------------
# The pop-up window
# ---------------------------------------------------------------------------

import math

# Each look ("theme") is just a set of colours and an emblem style.
THEMES = {
    "atom": {
        "panel": "#14141f", "border": "#2e2e48", "fg": "#f4f4fa", "dim": "#8e8ea8",
        "field": "#22223a", "alpha": 0.94, "emblem": "atom",
        "title_font": ("Helvetica Neue", 20, "bold"), "font": "Helvetica Neue",
        "states": {"idle": "#6c5ce7", "listening": "#ff4f8b", "thinking": "#ffb020", "speaking": "#3ec7ff"},
    },
    "orb": {
        "panel": "#14141f", "border": "#2e2e48", "fg": "#f4f4fa", "dim": "#8e8ea8",
        "field": "#22223a", "alpha": 0.94, "emblem": "orb",
        "title_font": ("Helvetica Neue", 20, "bold"), "font": "Helvetica Neue",
        "states": {"idle": "#6c5ce7", "listening": "#ff4f8b", "thinking": "#ffb020", "speaking": "#3ec7ff"},
    },
    "light": {
        "panel": "#fbfbfd", "border": "#dcdce2", "fg": "#1d1d1f", "dim": "#86868b",
        "field": "#eeeef2", "alpha": 0.97, "emblem": "dot",
        "title_font": ("Helvetica Neue", 20, "bold"), "font": "Helvetica Neue",
        "states": {"idle": "#a1a1a6", "listening": "#0a84ff", "thinking": "#ff9f0a", "speaking": "#30d158"},
    },
    "gold": {
        "panel": "#0d0b07", "border": "#6b5420", "fg": "#f5e6b8", "dim": "#a8925a",
        "field": "#1d180c", "alpha": 0.95, "emblem": "eye",
        "title_font": ("Didot", 22, "bold"), "font": "Avenir Next",
        "states": {"idle": "#8a6d1f", "listening": "#ffd75e", "thinking": "#e0a526", "speaking": "#ffcf40"},
    },
}

STATE_LABELS = {"listening": "Listening…", "thinking": "Thinking…", "speaking": "", "idle": ""}


def _mix(c1, c2, t):
    """Blend two #rrggbb colours. t=0 gives c1, t=1 gives c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def _rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


class Window:
    """A small, rounded, always-on-top window in the top-right corner of the screen."""

    WIDTH = 400
    PAD = 20
    EMBLEM = 46  # size of the animated orb / dot / eye (the atom is drawn bigger)

    def __init__(self, on_typed):
        self.t = THEMES.get(THEME, THEMES["atom"])
        if self.t["emblem"] == "atom":
            self.EMBLEM = 72
        self.on_typed = on_typed
        self.hide_job = None
        self.state = "idle"
        self.colour = self.t["states"]["idle"]
        self.phase = 0.0

        self.root = tk.Tk()
        self.root.title("Osiris")
        self.root.attributes("-topmost", True)
        self.root.resizable(False, False)

        # See-through window with rounded corners (macOS only; elsewhere it's square).
        clear = self.t["panel"]
        if FRAMELESS:
            self.root.overrideredirect(True)
        try:
            self.root.attributes("-transparent", True)
            clear = "systemTransparent"
            self.root.configure(bg=clear)
        except tk.TclError:
            self.root.configure(bg=clear)
        try:
            self.root.attributes("-alpha", self.t["alpha"])
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(self.root, width=self.WIDTH, height=200, bg=clear, highlightthickness=0)
        self.canvas.pack()
        c, t, P = self.canvas, self.t, self.PAD

        self.panel = _rounded_rect(c, 1, 1, self.WIDTH - 1, 199, 26, fill=t["panel"], outline=t["border"], width=1)

        # Emblem area (drawn every frame by _animate).
        self.ex, self.ey = P + self.EMBLEM / 2, P + self.EMBLEM / 2

        tx = P + self.EMBLEM + 14
        c.create_text(tx, P + self.EMBLEM / 2 - 20, text="Osiris", anchor="nw", fill=t["fg"], font=t["title_font"])
        self.status = c.create_text(tx, P + self.EMBLEM / 2 + 12, text="", anchor="nw", fill=t["dim"], font=(t["font"], 12))
        self.close_btn = c.create_text(self.WIDTH - P, P, text="✕", anchor="ne", fill=t["dim"], font=(t["font"], 13))
        c.tag_bind(self.close_btn, "<Button-1>", lambda e: self.hide())

        top = P + self.EMBLEM + 14
        textw = self.WIDTH - 2 * P
        self.heard = c.create_text(P, top, text="", anchor="nw", width=textw,
                                   fill=t["dim"], font=(t["font"], 13, "italic"))
        self.answer = c.create_text(P, top, text="", anchor="nw", width=textw,
                                    fill=t["fg"], font=(t["font"], 16))

        self.entry = tk.Entry(self.root, bg=t["field"], fg=t["fg"], insertbackground=t["fg"],
                              relief="flat", highlightthickness=0, bd=0, font=(t["font"], 13))
        self.entry_win = c.create_window(P, 0, anchor="nw", window=self.entry, width=textw, height=30)
        self.placeholder = True
        self._show_placeholder()
        self.entry.bind("<Return>", self._typed)
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<Button-1>", lambda e: (self.root.focus_force(), self.entry.focus_set()))
        self.root.bind("<Escape>", lambda e: self.hide())

        # Drag the window by its background.
        c.bind("<Button-1>", self._drag_start)
        c.bind("<B1-Motion>", self._drag_move)

        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self._layout()
        x = self.root.winfo_screenwidth() - self.WIDTH - 16
        self.root.geometry(f"+{x}+40")
        self._animate()

    # -- typing ---------------------------------------------------------------

    def _show_placeholder(self):
        self.entry.delete(0, "end")
        self.entry.insert(0, "Type to Osiris…")
        self.entry.config(fg=self.t["dim"])
        self.placeholder = True

    def _focus_in(self, _event):
        self._cancel_hide()
        if self.placeholder:
            self.entry.delete(0, "end")
            self.entry.config(fg=self.t["fg"])
            self.placeholder = False

    def _typed(self, _event):
        text = "" if self.placeholder else self.entry.get().strip()
        self.entry.delete(0, "end")
        if text:
            self.on_typed(text)

    # -- moving ---------------------------------------------------------------

    def _drag_start(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _drag_move(self, e):
        dx, dy = self._drag
        self.root.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

    # -- layout ---------------------------------------------------------------

    def _layout(self):
        """Stack the text blocks and grow or shrink the window to fit."""
        c, P = self.canvas, self.PAD
        y = P + self.EMBLEM + 14
        for item in (self.heard, self.answer):
            c.coords(item, P, y)
            box = c.bbox(item)
            if c.itemcget(item, "text") and box:
                y = box[3] + 8
        y = max(y, P + self.EMBLEM + 30)
        c.coords(self.entry_win, P, y + 4)
        h = y + 4 + 30 + P
        c.config(height=h)
        c.delete(self.panel)
        self.panel = _rounded_rect(c, 1, 1, self.WIDTH - 1, h - 1, 26,
                                   fill=self.t["panel"], outline=self.t["border"], width=1)
        c.tag_lower(self.panel)

    # -- animation ------------------------------------------------------------

    def _animate(self):
        c, t = self.canvas, self.t
        speed = {"idle": 0.04, "listening": 0.22, "thinking": 0.14, "speaking": 0.3}[self.state]
        self.phase += speed
        target = t["states"][self.state]
        self.colour = _mix(self.colour, target, 0.2)   # fade smoothly between colours
        pulse = (math.sin(self.phase) + 1) / 2          # 0..1
        if self.state == "speaking":
            pulse = abs(math.sin(self.phase * 1.7)) * 0.6 + abs(math.sin(self.phase * 0.9)) * 0.4

        c.delete("emblem")
        x, y, R = self.ex, self.ey, self.EMBLEM / 2
        style = t["emblem"]
        if style == "atom":
            self._draw_atom(x, y, R, pulse)
        elif style == "orb":
            # A soft glow made of rings fading into the panel colour.
            glow = 4 + 8 * pulse
            for i in range(6, 0, -1):
                rr = R * 0.62 + glow * i / 6
                c.create_oval(x - rr, y - rr, x + rr, y + rr, outline="",
                              fill=_mix(t["panel"], self.colour, 0.14 + (6 - i) * 0.07), tags="emblem")
            core = R * (0.55 + 0.1 * pulse)
            c.create_oval(x - core, y - core, x + core, y + core, outline="", fill=self.colour, tags="emblem")
            hi = core * 0.45
            c.create_oval(x - hi - core * 0.25, y - hi - core * 0.3, x + hi - core * 0.25, y + hi - core * 0.3,
                          outline="", fill=_mix(self.colour, "#ffffff", 0.45), tags="emblem")
        elif style == "dot":
            ring = R * (0.55 + 0.35 * pulse)
            if self.state != "idle":
                c.create_oval(x - ring, y - ring, x + ring, y + ring, outline=_mix(t["panel"], self.colour, 0.5),
                              width=2, tags="emblem")
            dot = R * 0.38
            c.create_oval(x - dot, y - dot, x + dot, y + dot, outline="", fill=self.colour, tags="emblem")
        else:  # Egyptian eye
            gl = _mix(t["panel"], self.colour, 0.35 + 0.35 * pulse)
            w2, h2 = R * 0.95, R * 0.42
            for col, width in ((gl, 5), (self.colour, 2)):
                c.create_line(x - w2, y, x - w2 * 0.4, y - h2, x + w2 * 0.4, y - h2, x + w2, y,
                              x + w2 * 0.4, y + h2 * 0.8, x - w2 * 0.4, y + h2 * 0.8, x - w2, y,
                              smooth=True, fill=col, width=width, tags="emblem")
            # brow and the classic tail under the eye
            c.create_line(x - w2, y - h2 * 1.6, x + w2 * 0.9, y - h2 * 1.9, smooth=True,
                          fill=self.colour, width=3, tags="emblem")
            c.create_line(x - w2 * 0.1, y + h2 * 0.8, x - w2 * 0.25, y + R * 0.95,
                          fill=self.colour, width=2, tags="emblem")
            c.create_line(x + w2 * 0.25, y + h2 * 0.75, x + w2 * 0.55, y + R * 0.75, x + w2 * 0.85, y + R * 0.55,
                          smooth=True, fill=self.colour, width=2, tags="emblem")
            pr = h2 * (0.55 + 0.25 * pulse)
            c.create_oval(x - pr, y - pr, x + pr, y + pr, outline="", fill=self.colour, tags="emblem")

        self.root.after(33, self._animate)

    def _draw_atom(self, x, y, R, pulse):
        """A glowing nucleus with three electrons racing around tilted orbits."""
        c, t = self.canvas, self.t
        col = self.colour
        # Electrons move faster when Osiris is busy.
        self.spin = getattr(self, "spin", 0.0) + {"idle": 0.03, "listening": 0.12,
                                                   "thinking": 0.2, "speaking": 0.14}[self.state]
        a, b = R * 0.98, R * 0.36           # orbit size (long and short radius)
        steps = 48
        for k in range(3):
            tilt = math.pi / 3 * k + 0.35
            ct, st = math.cos(tilt), math.sin(tilt)

            def point(angle):
                ex, ey = a * math.cos(angle), b * math.sin(angle)
                return x + ex * ct - ey * st, y + ex * st + ey * ct

            pts = []
            for i in range(steps + 1):
                pts.extend(point(2 * math.pi * i / steps))
            c.create_line(pts, fill=_mix(t["panel"], col, 0.22), width=4, smooth=True, tags="emblem")
            c.create_line(pts, fill=_mix(t["panel"], col, 0.8), width=1.5, smooth=True, tags="emblem")

            # The electron, with a short fading tail behind it.
            ang = self.spin * (1 + 0.15 * k) + k * 2.1
            for j in range(5, 0, -1):
                tx, ty = point(ang - j * 0.12)
                r = 1.2 + 0.3 * (5 - j)
                c.create_oval(tx - r, ty - r, tx + r, ty + r, outline="",
                              fill=_mix(t["panel"], col, 0.15 * (6 - j)), tags="emblem")
            ex, ey = point(ang)
            for r, mix in ((6.5, 0.3), (4.5, 0.6)):
                c.create_oval(ex - r, ey - r, ex + r, ey + r, outline="",
                              fill=_mix(t["panel"], col, mix), tags="emblem")
            c.create_oval(ex - 3, ey - 3, ex + 3, ey + 3, outline="",
                          fill=_mix(col, "#ffffff", 0.6), tags="emblem")

        # Glowing nucleus in the middle.
        glow = R * (0.16 + 0.06 * pulse)
        for i in range(5, 0, -1):
            rr = glow + i * 1.8
            c.create_oval(x - rr, y - rr, x + rr, y + rr, outline="",
                          fill=_mix(t["panel"], col, 0.12 + (5 - i) * 0.1), tags="emblem")
        core = R * (0.15 + 0.03 * pulse)
        c.create_oval(x - core, y - core, x + core, y + core, outline="", fill=col, tags="emblem")
        hi = core * 0.45
        c.create_oval(x - hi - core * 0.3, y - hi - core * 0.3, x + hi - core * 0.3, y + hi - core * 0.3,
                      outline="", fill=_mix(col, "#ffffff", 0.5), tags="emblem")

    # -- used by the rest of Osiris -------------------------------------------

    def _cancel_hide(self):
        if self.hide_job:
            self.root.after_cancel(self.hide_job)
            self.hide_job = None

    def show(self):
        self._cancel_hide()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)

    def hide(self):
        self._cancel_hide()
        self.root.withdraw()

    def hide_later(self, seconds=None):
        self._cancel_hide()
        self.hide_job = self.root.after(int((seconds or HIDE_AFTER_SECONDS) * 1000), self.hide)

    def set_state(self, state):
        self.state = state if state in STATE_LABELS else "idle"
        self.canvas.itemconfig(self.status, text=STATE_LABELS[self.state])

    def set_heard(self, text):
        self.canvas.itemconfig(self.heard, text=f"“{text}”" if text else "")
        self._layout()

    def set_answer(self, text):
        self.canvas.itemconfig(self.answer, text=text)
        self._layout()


# ---------------------------------------------------------------------------
# Listening
# ---------------------------------------------------------------------------

class Listener(threading.Thread):
    """Listens to the microphone forever and sends events to the window."""

    SAMPLE_RATE = 16000

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.audio = queue.Queue()

    def _callback(self, indata, frames, time_info, status):
        if not speaking.is_set():
            self.audio.put(bytes(indata))

    @staticmethod
    def _strip_name(text):
        rest = find_wake_word(text)
        return rest if rest else text

    def run(self):
        try:
            import sounddevice as sd
            from vosk import Model, KaldiRecognizer, SetLogLevel
            SetLogLevel(-1)
            self.events.put(("status", "Loading speech model (first time downloads ~40 MB)…"))
            model = Model(lang="en-us")
        except Exception as e:
            self.events.put(("error", f"Couldn't start speech recognition: {e}"))
            return

        def new_recognizer():
            return KaldiRecognizer(model, self.SAMPLE_RATE)

        rec = new_recognizer()
        awake = False          # True after the wake word, while waiting for a request
        awake_since = 0.0
        partial_woke = False   # the wake word showed up in a partial result
        was_speaking = False
        following = False      # listening for a follow-up question (no name needed)

        try:
            stream = sd.RawInputStream(samplerate=self.SAMPLE_RATE, blocksize=8000,
                                       dtype="int16", channels=1, callback=self._callback)
        except Exception as e:
            self.events.put(("error", f"Couldn't open the microphone: {e}"))
            return

        print("Osiris is listening. Say \"Osiris\" to wake it up. (Press Ctrl+C here to quit.)")
        with stream:
            self.events.put(("ready", None))
            while True:
                try:
                    data = self.audio.get(timeout=0.5)
                except queue.Empty:
                    data = None

                if speaking.is_set():
                    was_speaking = True
                    continue
                if was_speaking:
                    # Forget anything half-heard while Osiris was talking.
                    was_speaking = False
                    rec = new_recognizer()
                    with self.audio.mutex:
                        self.audio.queue.clear()
                    continue
                if follow_up.is_set():
                    follow_up.clear()
                    rec = new_recognizer()
                    awake, following, awake_since = True, True, time.time()
                if data is None and not awake:
                    continue

                limit = FOLLOW_UP_SECONDS if following else LISTEN_SECONDS
                if awake and time.time() - awake_since > limit:
                    # Nobody said anything after the wake word.
                    final = json.loads(rec.FinalResult()).get("text", "")
                    rec = new_recognizer()
                    awake = False
                    if following and not final:
                        self.events.put(("followup_end", None))
                    else:
                        self.events.put(("command", self._strip_name(final)))
                    following = False
                    continue
                if data is None:
                    continue

                if rec.AcceptWaveform(data):
                    text = json.loads(rec.Result()).get("text", "")
                    if not text:
                        continue
                    if awake:
                        awake = False
                        following = False
                        rec = new_recognizer()
                        self.events.put(("command", self._strip_name(text)))
                        continue
                    rest = find_wake_word(text)
                    if rest is None and partial_woke:
                        rest = ""  # the name was heard a moment ago; wait for the request
                    partial_woke = False
                    if rest is not None:
                        if rest:
                            # "Osiris, what time is it" said in one go.
                            self.events.put(("wake", None))
                            self.events.put(("command", rest))
                        else:
                            self.events.put(("wake", None))
                            awake, awake_since = True, time.time()
                        rec = new_recognizer()
                else:
                    partial = json.loads(rec.PartialResult()).get("partial", "")
                    if not partial:
                        continue
                    if awake:
                        awake_since = time.time()  # still talking, keep waiting
                        self.events.put(("partial", partial))
                    elif find_wake_word(partial) is not None:
                        partial_woke = True
                        self.events.put(("wake", None))
                        self.events.put(("partial", find_wake_word(partial)))


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------

class Osiris:
    def __init__(self):
        self.events = queue.Queue()
        self.brain = Brain()
        skills.SETTINGS.update(location=LOCATION, temperature_unit=TEMPERATURE_UNIT,
                               alert=lambda text: self.events.put(("alert", text)))
        self.window = Window(on_typed=lambda t: self.events.put(("command", t)))
        self.busy = False
        self.awake_shown = False

    def start(self):
        Listener(self.events).start()
        self.window.set_state("idle")
        self.window.set_heard("")
        if self.brain.client:
            self.window.set_answer("Starting up…")
        else:
            self.window.set_answer("Starting up… (No Claude API key found, so I'll only do simple things.)")
        self.window.root.after(100, self._poll)
        self.window.root.mainloop()

    def _poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                self._handle(kind, value)
        except queue.Empty:
            pass
        self.window.root.after(100, self._poll)

    def _handle(self, kind, value):
        w = self.window
        if kind == "ready":
            w.set_answer("Ready! Say “Osiris” any time.")
            w.hide_later(4)
        elif kind == "status":
            w.set_answer(value)
            w.show()
        elif kind == "error":
            w.set_state("idle")
            w.set_answer(value)
            w.show()
            print(value, file=sys.stderr)
        elif kind == "wake":
            if self.busy or self.awake_shown:
                return
            self.awake_shown = True
            chime()
            w.set_state("listening")
            w.set_heard("")
            w.set_answer("")
            w.show()
        elif kind == "partial":
            if value:
                w.set_heard(value)
        elif kind == "command":
            self.awake_shown = False
            if self.busy:
                return
            if not value.strip():
                w.set_state("idle")
                w.set_answer("I didn't catch that. Say “Osiris” to try again.")
                w.hide_later(4)
                return
            w.show()
            w.set_heard(value)
            w.set_state("thinking")
            w.set_answer("")
            self.busy = True
            threading.Thread(target=self._respond, args=(value,), daemon=True).start()
        elif kind == "answer":
            w.set_state("speaking")
            w.set_answer(value or "Done.")
        elif kind == "done":
            self.busy = False
            if value and FOLLOW_UP_SECONDS > 0:
                # Keep listening a few seconds for a follow-up question.
                w.set_state("listening")
                self.awake_shown = True
                follow_up.set()
            else:
                w.set_state("idle")
                w.hide_later(HIDE_AFTER_SECONDS if value else 2)
        elif kind == "followup_end":
            self.awake_shown = False
            w.set_state("idle")
            w.hide_later(3)
        elif kind == "alert":
            # A timer or reminder went off.
            chime("Glass")
            w.show()
            w.set_heard("")
            w.set_state("speaking")
            w.set_answer("⏰ " + value)
            threading.Thread(target=self._announce, args=(value,), daemon=True).start()
        elif kind == "alert_done":
            if not self.busy:
                w.set_state("idle")
                w.hide_later(15)
        elif kind == "quit":
            w.root.destroy()

    def _announce(self, text):
        time.sleep(0.8)
        speak(text)
        self.events.put(("alert_done", None))

    def _respond(self, text):
        if re.search(r"\b(quit|exit|close|shut down|turn off) (osiris|yourself)\b|^(quit|exit)$", text.lower()):
            self.events.put(("answer", "Goodbye!"))
            speak("Goodbye!")
            self.events.put(("quit", None))
            return
        try:
            reply = skills.handle(text)
        except Exception as e:  # a skill broke: tell the user rather than freeze
            print("Skill error:", e, file=sys.stderr)
            reply = "Sorry, something went wrong doing that."
        if reply is None:
            reply = self.brain.ask(text)
        else:
            self.brain.remember(text, reply)
        self.events.put(("answer", reply))
        if reply:
            speak(reply)
        self.events.put(("done", reply))


def only_one_osiris():
    """Stop here if Osiris is already running (for example, started at login)."""
    import fcntl
    global _lock_file
    _lock_file = open(Path.home() / ".osiris.lock", "w")
    try:
        fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Osiris is already running. Say \"Osiris\" to use it, or say \"Osiris, quit\" to stop it.")
        sys.exit(0)


def hide_dock_icon():
    """Keep Osiris out of the Dock, like Siri."""
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().setActivationPolicy_(1)  # 1 = accessory app
    except Exception:
        pass


if __name__ == "__main__":
    only_one_osiris()
    try:
        app = Osiris()
        hide_dock_icon()
        app.start()
    except KeyboardInterrupt:
        print("\nBye!")
