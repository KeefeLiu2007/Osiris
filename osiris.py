"""
Osiris - a voice assistant for your Mac.

Say its name and a small window pops up in the corner of your screen.
Then ask something, like "What time is it?" or "Set a timer for 5 minutes".
You can also type into the box in the window instead of talking.

How it fits together (each part is its own file):
  settings.example.toml / settings.toml   everything you can change, no coding needed
  skills.py       things Osiris does itself: timers, volume, weather, your own commands...
  my_skills/      your own add-ons, written in Python (see CUSTOMISING.md)
  brain.py        the AI for everything else: Claude or Ollama
  osiris.py       this file: listening, the window, the voice, and gluing it all together
"""

import json
from array import array
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

import config
import skills
from brain import Brain
from hearing import Transcriber, is_phantom, strip_name
from config import HERE, SETTINGS

NAME = SETTINGS["assistant"]["name"]

# ---------------------------------------------------------------------------
# Talking
# ---------------------------------------------------------------------------

speaking = threading.Event()   # set while Osiris is talking, so it doesn't hear itself
follow_up = threading.Event()  # set when Osiris should listen for a follow-up without its name
_speech_lock = threading.Lock()

_voice = None


def pick_voice():
    """Choose the best-sounding English voice installed on this Mac."""
    if SETTINGS["voice"].get("name"):
        return SETTINGS["voice"]["name"]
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


def speak(text):
    """Say text out loud with the Mac's built-in voice (blocks until done)."""
    speak_all([text])


_hush = threading.Event()   # set to stop talking mid-answer
_say = None                 # the "say" program while it's talking


def stop_talking():
    """Stop speaking straight away (clicking the atom does this)."""
    _hush.set()
    proc = _say
    if proc is not None:
        try:
            proc.terminate()
        except Exception:
            pass


def speak_all(sentences):
    """Say each sentence as it arrives (any iterable, even one still being filled),
    keeping the "speaking" flag on the whole time so Osiris doesn't hear itself."""
    global _voice, _say
    with _speech_lock:
        speaking.set()
        _hush.clear()
        try:
            if _voice is None:
                _voice = pick_voice() or ""
            cmd = ["say"]
            if _voice:
                cmd += ["-v", _voice]
            if SETTINGS["voice"].get("rate"):
                cmd += ["-r", str(SETTINGS["voice"]["rate"])]
            for text in sentences:
                if text and text.strip() and not _hush.is_set():
                    _say = subprocess.Popen(cmd + [text])
                    _say.wait()
                    _say = None
        finally:
            time.sleep(0.3)
            speaking.clear()


def loudness(pcm16):
    """How loud a bit of 16-bit audio is (root mean square)."""
    samples = array("h", pcm16)
    if not samples:
        return 0.0
    return (sum(x * x for x in samples[::4]) / len(samples[::4])) ** 0.5


def find_wake_word(text):
    """If the text contains the wake word, return the words after it. Else None."""
    t = " " + text.lower() + " "
    best = None
    for w in SETTINGS["assistant"]["wake_words"] + [NAME]:
        w = w.lower()
        i = t.find(" " + w + " ")
        if i != -1 and (best is None or i < best[0]):
            best = (i, i + len(w) + 2)
    if best is None:
        return None
    return t[best[1]:].strip()


def chime(sound="Tink"):
    subprocess.Popen(["afplay", f"/System/Library/Sounds/{sound}.aiff"])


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


def load_theme():
    look = SETTINGS["look"]
    t = dict(THEMES.get(look["theme"], THEMES["atom"]))
    t["states"] = dict(t["states"])
    # Colours you changed in settings.toml
    names = {"panel": "panel", "text": "fg", "dim_text": "dim", "field": "field", "border": "border"}
    for key, value in (look.get("colours") or {}).items():
        if key in names:
            t[names[key]] = value
        elif key in t["states"]:
            t["states"][key] = value
    return t


class Window:
    """A small, rounded, always-on-top window in the top-right corner of the screen."""

    WIDTH = 400
    PAD = 20
    EMBLEM = 46  # size of the animated orb / dot / eye (the atom is drawn bigger)

    def __init__(self, on_typed):
        look = SETTINGS["look"]
        self.t = load_theme()
        self.WIDTH = int(look.get("width", 400))
        if self.t["emblem"] == "atom":
            self.EMBLEM = 72
        self.on_typed = on_typed
        self.hide_job = None
        self.state = "idle"
        self.colour = self.t["states"]["idle"]
        self.phase = 0.0

        self.root = tk.Tk()
        self.root.title(NAME)
        self.root.attributes("-topmost", True)
        self.root.resizable(False, False)

        # See-through window with rounded corners (macOS only; elsewhere it's square).
        clear = self.t["panel"]
        if SETTINGS["look"]["frameless"]:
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
        c.create_text(tx, P + self.EMBLEM / 2 - 20, text=NAME, anchor="nw", fill=t["fg"], font=t["title_font"])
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
        self.entry.insert(0, f"Type to {NAME}…")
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
        bare = getattr(self, "bare", False)  # floating on the desktop with nothing behind it
        # With nothing behind it, fades go towards a darker shade of the same colour
        # (never black), so there are no dark outlines.
        base = _mix(col, "#000000", 0.35) if bare else t["panel"]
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
            if bare:
                c.create_line(pts, fill=col, width=2, smooth=True, tags="emblem")
            else:
                c.create_line(pts, fill=_mix(t["panel"], col, 0.22), width=4, smooth=True, tags="emblem")
                c.create_line(pts, fill=_mix(t["panel"], col, 0.8), width=1.5, smooth=True, tags="emblem")

            # The electron, with a short fading tail behind it.
            ang = self.spin * (1 + 0.15 * k) + k * 2.1
            for j in range(5, 0, -1):
                tx, ty = point(ang - j * 0.12)
                r = 1.2 + 0.3 * (5 - j)
                c.create_oval(tx - r, ty - r, tx + r, ty + r, outline="",
                              fill=_mix(base, col, 0.4 + 0.1 * (6 - j) if bare else 0.15 * (6 - j)), tags="emblem")
            ex, ey = point(ang)
            rings = ((5, 1.0),) if bare else ((6.5, 0.3), (4.5, 0.6))
            for r, mix in rings:
                c.create_oval(ex - r, ey - r, ex + r, ey + r, outline="",
                              fill=_mix(base, col, mix), tags="emblem")
            c.create_oval(ex - 3, ey - 3, ex + 3, ey + 3, outline="",
                          fill=_mix(col, "#ffffff", 0.6), tags="emblem")

        # Glowing nucleus in the middle.
        glow = R * (0.16 + 0.06 * pulse)
        if bare:
            rr = glow + 5  # a soft halo in the atom's own colour
            c.create_oval(x - rr, y - rr, x + rr, y + rr, outline="", fill=_mix(base, col, 0.55),
                          tags="emblem")
        else:
            for i in range(5, 0, -1):
                rr = glow + i * 1.8
                c.create_oval(x - rr, y - rr, x + rr, y + rr, outline="",
                              fill=_mix(t["panel"], col, 0.12 + (5 - i) * 0.1), tags="emblem")
        core = R * (0.2 if bare else 0.15 + 0.03 * pulse)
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
        self.hide_job = self.root.after(int((seconds or SETTINGS["look"]["hide_after_seconds"]) * 1000), self.hide)

    def set_state(self, state):
        self.state = state if state in STATE_LABELS else "idle"
        self.canvas.itemconfig(self.status, text=STATE_LABELS[self.state])

    def set_heard(self, text):
        self.canvas.itemconfig(self.heard, text=f"“{text}”" if text else "")
        self._layout()

    def set_answer(self, text):
        self.canvas.itemconfig(self.answer, text=text)
        self._layout()


class SubtitleWindow(Window):
    """Just the floating atom in the corner, with what Osiris says as subtitles
    at the bottom of the screen. Click the atom to type instead of talking."""

    SIZE = 120  # the atom's little window

    def __init__(self, on_typed):
        look = SETTINGS["look"]
        self.t = load_theme()
        self.EMBLEM = int(look.get("atom_size", 84))
        self.SIZE = self.EMBLEM + 36
        self.bare = True  # draw without the dark panel behind
        self.on_typed = on_typed
        self.hide_job = None
        self.state = "idle"
        self.colour = self.t["states"]["idle"]
        self.phase = 0.0
        self.heard_text = self.answer_text = ""
        self.typing = False

        # The atom
        self.root = tk.Tk()
        self.root.title(NAME)
        self.canvas = self._floating(self.root, self.SIZE, self.SIZE)
        self.ex = self.ey = self.SIZE / 2
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"{self.SIZE}x{self.SIZE}+{sw - self.SIZE - 16}+30")

        # The subtitles
        self.subs = tk.Toplevel(self.root)
        self.sub_w = min(int(look.get("subtitle_width", 900)), int(sw * 0.8))
        self.sub_canvas = self._floating(self.subs, self.sub_w, 80)
        t = self.t
        self.entry = tk.Entry(self.subs, bg=t["field"], fg=t["fg"], insertbackground=t["fg"],
                              relief="flat", highlightthickness=0, bd=0, font=(t["font"], 15))
        self.entry.bind("<Return>", self._typed)
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<Escape>", lambda e: self._stop_typing())
        self.placeholder = True
        self._show_placeholder()
        for w in (self.root, self.subs):
            w.bind("<Escape>", lambda e: self.hide())
            w.protocol("WM_DELETE_WINDOW", self.hide)
        self.subs.withdraw()
        self._animate()

    def _floating(self, win, w, h):
        """A borderless, see-through, always-on-top window."""
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        clear = self.t["panel"]
        try:
            win.attributes("-transparent", True)
            clear = "systemTransparent"
        except tk.TclError:
            pass
        win.configure(bg=clear)
        canvas = tk.Canvas(win, width=w, height=h, bg=clear, highlightthickness=0)
        canvas.pack()
        return canvas

    # -- clicking and dragging the atom -----------------------------------------

    def _press(self, e):
        self._drag_start(e)
        self._pressed_at = (e.x_root, e.y_root)

    def _release(self, e):
        x0, y0 = self._pressed_at
        if abs(e.x_root - x0) < 5 and abs(e.y_root - y0) < 5:  # a click, not a drag
            if speaking.is_set():
                stop_talking()
            else:
                self._stop_typing() if self.typing else self._start_typing()

    def _start_typing(self):
        self.typing = True
        self._cancel_hide()
        self._layout()
        self.subs.focus_force()
        self.entry.focus_set()

    def _stop_typing(self):
        self.typing = False
        self._layout()
        self.hide_later(3)

    def _typed(self, event):
        super()._typed(event)
        self.typing = False
        self._layout()

    # -- subtitles ---------------------------------------------------------------

    def _layout(self):
        c, t, W, P = self.sub_canvas, self.t, self.sub_w, 18
        c.delete("all")
        heard = self.heard_text
        if not heard and not self.answer_text and self.state == "listening":
            heard = "Listening…"
        y = P
        look = SETTINGS["look"]
        boxed = look.get("subtitle_background", False)
        # Without the box, a faint shadow just behind the letters keeps them readable
        # on light and dark backgrounds.
        shadow = (not boxed) and look.get("subtitle_shadow", True)
        try:
            fg = t["fg"].lstrip("#")
            light_text = sum(int(fg[i:i + 2], 16) for i in (0, 2, 4)) > 380
        except ValueError:
            light_text = True
        shade = "#1c1c22" if light_text else "#f4f4f6"

        def line(text, colour, font):
            if shadow:
                c.create_text(W / 2 + 1, y + 1, text=text, anchor="n", width=W - 3 * P, justify="center",
                              fill=shade, font=font, tags="shadow")
            c.create_text(W / 2, y, text=text, anchor="n", width=W - 3 * P, justify="center",
                          fill=colour, font=font, tags="text")
            return c.bbox("text")[3] + 6

        if heard:
            y = line(heard, t["dim"] if boxed else _mix(t["dim"], t["fg"], 0.5), (t["font"], 14, "italic"))
        if self.answer_text:
            y = line(self.answer_text, t["fg"], (t["font"], int(look.get("subtitle_size", 20)), "bold"))
        if self.typing:
            c.create_window(P, y + 4, anchor="nw", window=self.entry, width=W - 2 * P, height=34)
            y += 4 + 34 + 6
        if y == P:  # nothing to show
            self.subs.withdraw()
            return
        h = y + P - 6
        box = c.bbox("text")
        left, right = (P, W - P) if self.typing or not box else (box[0] - P, box[2] + P)
        if boxed or self.typing:
            pill = _rounded_rect(c, left, 1, right, h - 1, 22, fill=t["panel"], outline="", width=0)
            c.tag_lower(pill)
        c.config(height=h)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.subs.geometry(f"{W}x{h}+{(sw - W) // 2}+{sh - h - 90}")
        self.subs.deiconify()
        self.subs.lift()
        self.subs.attributes("-topmost", True)
        try:
            self.subs.attributes("-alpha", self.t["alpha"])
        except tk.TclError:
            pass

    # -- used by the rest of Osiris ----------------------------------------------

    def show(self):
        super().show()
        self._layout()

    def hide(self):
        self._cancel_hide()
        self.typing = False
        self.heard_text = self.answer_text = ""
        self.root.withdraw()
        self.subs.withdraw()

    def set_state(self, state):
        self.state = state if state in STATE_LABELS else "idle"
        self._layout()

    def set_heard(self, text):
        self.heard_text = f"“{text}”" if text else ""
        self._layout()

    def set_answer(self, text):
        self.answer_text = text
        self._layout()


class NativeSubtitleWindow(SubtitleWindow):
    """The same floating atom and subtitles, but drawn with real Mac windows
    (see mac_overlay.py), so only the atom and the words show, with no box behind."""

    def __init__(self, on_typed):
        import mac_overlay  # fails here (before any window exists) if AppKit isn't installed
        look = SETTINGS["look"]
        self.t = load_theme()
        self.on_typed = on_typed
        self.hide_job = None
        self.state = "idle"
        self.colour = self.t["states"]["idle"]
        self.phase = self.spin = 0.0
        self.heard_text = self.answer_text = ""
        self.typing = False
        self.visible = False

        self.root = tk.Tk()  # Tk still runs everything; its own window stays hidden
        self.root.title(NAME)
        self.root.withdraw()
        try:
            self.overlay = mac_overlay.Overlay(int(look.get("atom_size", 84)), self._clicked, look, self.t)
        except Exception:
            self.root.destroy()
            raise

        # The typing box: a small normal window that appears when you click the atom.
        t = self.t
        self.type_win = tk.Toplevel(self.root)
        self.type_win.overrideredirect(True)
        self.type_win.attributes("-topmost", True)
        self.type_win.configure(bg=t["field"])
        self.entry = tk.Entry(self.type_win, bg=t["field"], fg=t["fg"], insertbackground=t["fg"],
                              relief="flat", highlightthickness=0, bd=0, font=(t["font"], 15))
        self.entry.pack(padx=14, pady=8, fill="x")
        self.entry.bind("<Return>", self._typed)
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<Escape>", lambda e: self._stop_typing())
        self.placeholder = True
        self._show_placeholder()
        self.type_win.withdraw()
        self._animate()

    def _clicked(self):
        if speaking.is_set():
            stop_talking()  # click the atom to make Osiris stop talking
        elif self.typing:
            self._stop_typing()
        else:
            self._start_typing()

    def _start_typing(self):
        self.typing = True
        self._cancel_hide()
        self._layout()
        self.type_win.focus_force()
        self.entry.focus_set()

    def _animate(self):
        speed = {"idle": 0.04, "listening": 0.22, "thinking": 0.14, "speaking": 0.3}[self.state]
        self.phase += speed
        self.spin += {"idle": 0.03, "listening": 0.12, "thinking": 0.2, "speaking": 0.14}[self.state]
        self.colour = _mix(self.colour, self.t["states"][self.state], 0.2)
        pulse = (math.sin(self.phase) + 1) / 2
        if self.state == "speaking":
            pulse = abs(math.sin(self.phase * 1.7)) * 0.6 + abs(math.sin(self.phase * 0.9)) * 0.4
        if self.visible:
            try:
                self.overlay.draw(self.colour, self.spin, pulse)
            except Exception as e:
                print("Drawing error:", e, file=sys.stderr)
        self.root.after(33, self._animate)

    def _layout(self):
        heard = self.heard_text
        if not heard and not self.answer_text and self.state == "listening":
            heard = "Listening…"
        if not self.visible:
            heard = answer = ""
        else:
            answer = self.answer_text
        top = self.overlay.set_subtitles(heard, answer)
        if self.typing and self.visible:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            w = min(int(SETTINGS["look"].get("subtitle_width", 900)), int(sw * 0.8))
            y = (top if top is not None else sh - 120) - 52
            self.type_win.geometry(f"{w}x40+{(sw - w) // 2}+{y}")
            self.type_win.deiconify()
            self.type_win.lift()
        else:
            self.type_win.withdraw()

    def show(self):
        self._cancel_hide()
        self.visible = True
        self.overlay.show_atom()
        self._layout()

    def hide(self):
        self._cancel_hide()
        self.typing = False
        self.visible = False
        self.heard_text = self.answer_text = ""
        self.overlay.hide()
        self.type_win.withdraw()


# ---------------------------------------------------------------------------
# Listening
# ---------------------------------------------------------------------------

class Listener(threading.Thread):
    """Listens to the microphone forever and sends events to the window.

    Vosk (tiny) spots the wake word and where each sentence starts and ends.
    The audio of your request is then handed to Whisper, which is much better
    at understanding accents.
    """

    SAMPLE_RATE = 16000

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.audio = queue.Queue()

    def _callback(self, indata, frames, time_info, status):
        if not speaking.is_set():
            self.audio.put(bytes(indata))

    def _request(self, audio, vosk_text, had_name):
        self.events.put(("heard", (bytes(audio), vosk_text, had_name)))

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
        sentence = bytearray()  # audio of the sentence being spoken right now
        awake = False           # True after the wake word, while waiting for a request
        awake_since = 0.0
        partial_woke = False    # the wake word showed up in a partial result
        was_speaking = False
        following = False      # listening for a follow-up question (no name needed)
        min_speech = self.SAMPLE_RATE * 2 * 0.6  # 0.6 seconds of audio
        stop_after = float(SETTINGS["speech"].get("stop_after_silence", 0.7))
        noise = 300.0          # how loud the room is when nobody talks (learned as we go)
        heard_voice = False    # has anyone spoken in this sentence yet?
        quiet_for = 0.0        # seconds of silence since they last spoke
        spoke = False          # has anyone spoken since Osiris woke up?

        try:
            stream = sd.RawInputStream(samplerate=self.SAMPLE_RATE, blocksize=4000,
                                       dtype="int16", channels=1, callback=self._callback)
        except Exception as e:
            self.events.put(("error", f"Couldn't open the microphone: {e}"))
            return

        print(f"{NAME} is listening. Say \"{NAME}\" to wake it up. (Press Ctrl+C here to quit.)")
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
                    rec, sentence = new_recognizer(), bytearray()
                    heard_voice, quiet_for = False, 0.0
                    with self.audio.mutex:
                        self.audio.queue.clear()
                    continue
                if follow_up.is_set():
                    follow_up.clear()
                    rec, sentence = new_recognizer(), bytearray()
                    awake, following, awake_since = True, True, time.time()
                    heard_voice, quiet_for, spoke = False, 0.0, False
                if data is None and not awake:
                    continue

                limit = SETTINGS["speech"]["follow_up_seconds"] if following else SETTINGS["speech"]["listen_seconds"]
                if awake and time.time() - awake_since > limit:
                    # Time's up: use whatever was said, if anything.
                    final = json.loads(rec.FinalResult()).get("text", "")
                    if final or (spoke and len(sentence) > min_speech):
                        self._request(sentence, final, False)
                    elif following:
                        self.events.put(("followup_end", None))
                    else:
                        self.events.put(("nothing", None))  # woken, but nobody asked anything
                    rec, sentence = new_recognizer(), bytearray()
                    awake = following = False
                    continue
                if data is None:
                    continue

                sentence.extend(data)

                # Is someone talking? Compare this bit of sound with the room's background noise.
                level = loudness(data)
                if level > max(400.0, noise * 3):
                    heard_voice, quiet_for = True, 0.0
                    spoke = True
                else:
                    noise = noise * 0.95 + level * 0.05
                    quiet_for += len(data) / (self.SAMPLE_RATE * 2)
                # Stop as soon as you've finished talking to Osiris, rather than
                # waiting for the speech recognizer's own (slower) pause detection.
                cut = (awake or partial_woke) and heard_voice and stop_after > 0 and quiet_for >= stop_after

                ended = rec.AcceptWaveform(data)
                if ended or cut:
                    # A sentence just ended.
                    voiced = heard_voice
                    heard_voice, quiet_for = False, 0.0
                    text = json.loads(rec.Result() if ended else rec.FinalResult()).get("text", "")
                    audio, sentence = sentence, bytearray()
                    if awake:
                        # Only a real request: words, or at least a voice (not just room noise).
                        if text or (voiced and len(audio) > min_speech):
                            awake = following = False
                            rec = new_recognizer()
                            self._request(audio, text, False)
                        continue
                    rest = find_wake_word(text) if text else None
                    if rest is None and partial_woke:
                        if text:
                            # The name showed up while you were mid-sentence, but the full
                            # sentence says otherwise: it was a false alarm, so go back to sleep.
                            self.events.put(("nothing", None))
                        else:
                            rest = ""  # the name was heard a moment ago; wait for the request
                    partial_woke = False
                    if rest is not None:
                        spoke = False
                        self.events.put(("wake", None))
                        if rest:
                            # "Osiris, what time is it" said in one go.
                            self._request(audio, rest, True)
                        else:
                            awake, awake_since = True, time.time()
                        rec = new_recognizer()
                else:
                    if not awake and len(sentence) > self.SAMPLE_RATE * 2 * 20:
                        sentence = sentence[-self.SAMPLE_RATE * 2 * 10:]  # don't keep endless chatter
                    partial = json.loads(rec.PartialResult()).get("partial", "")
                    if not partial:
                        continue
                    if awake:
                        awake_since = time.time()  # still talking, keep waiting
                        self.events.put(("partial", partial))
                    elif find_wake_word(partial) is not None:
                        partial_woke = True
                        self.events.put(("wake", None))


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------

def _plain_words(text):
    return " ".join(re.sub(r"[^a-z' ]", " ", text.lower()).split())


def wants_to_quit(text):
    """"Quit", "Osiris, quit", "exit", "shut down Osiris", "close yourself"..."""
    t = _plain_words(text)
    me = re.escape(NAME.lower())
    return bool(re.fullmatch(rf"({me} )?(please )?(quit|exit|close|shut down|shutdown|turn off|switch off)"
                             rf"( (yourself|{me}|the app|now|please))*", t)
                or re.search(rf"\b(quit|exit|close|shut down|turn off|switch off) ({me}|yourself)\b", t))


def wants_to_dismiss(text):
    t = _plain_words(strip_name(text))
    return bool(re.fullmatch(r"(ok |okay )?(never ?mind|go away|stop listening|cancel|nothing|no thanks?|"
                             r"that's all|that's it|bye|goodbye|go to sleep|shush|be quiet|shut up)( please| thanks?)?", t))


def asks_which_ai(text):
    """Notice questions like "which AI are you using?" or "are you on Claude or Ollama?"."""
    t = re.sub(r"[^a-z ]", " ", text.lower())
    ais = r"(claude|claud|cloud|clawed|ollama|olama|llama|lama|gpt|chat gpt|chatgpt|gemma|gemini)"
    return bool(
        re.search(r"\b(which|what)\b.*\b(ai|a i|model|brain|llm|language model|engine)\b", t)
        or re.search(r"\b(are|is) (you|this|it)\b.*\b" + ais + r"\b", t)
        or re.search(r"\bwhat (are|is) (you|this) (running|powered|built|made) (on|by|with)\b", t)
        or re.search(r"\bwho (answers|made you|powers you)\b", t))


def wanted_ai(text):
    """Notice "switch to Ollama" / "use Claude", however the speech recognizer spelled it.
    Returns "claude", "ollama" or None."""
    t = text.lower()
    if not re.search(r"\b(switch|change|swap|use|go|move|turn|put)\b", t):
        return None
    words = re.sub(r"[^a-z ]", " ", t).split()
    # Only look at what comes after the verb ("switch to or lama" -> "to or lama")
    for i, w in enumerate(words):
        if w in ("switch", "change", "swap", "use", "go", "move", "turn", "put"):
            words = words[i + 1:]
            break
    joined = "".join(words)  # "or lama" -> "orlama", "o llama" -> "ollama"
    if re.search(r"l+ama|lamma|olam|llam|yama|lana\b", joined) or {"local", "offline"} & set(words):
        return "ollama"
    if {"claude", "claud", "cloud", "clawed", "clod", "clause", "claws", "clyde", "clued", "online"} & set(words) \
            or "claude" in joined:
        return "claude"
    return None




def make_window(on_typed):
    """The subtitles layout uses real Mac windows when it can (truly see-through),
    and falls back to Tk elsewhere."""
    if SETTINGS["look"].get("layout", "subtitles") != "subtitles":
        return Window(on_typed)
    if sys.platform == "darwin":
        try:
            return NativeSubtitleWindow(on_typed)
        except Exception as e:
            import traceback
            traceback.print_exc()
            config.problems.append(f"Couldn't make see-through windows, so the subtitles have a box ({e}). "
                                   "Try running: bash setup.sh")
    return SubtitleWindow(on_typed)


class Osiris:
    def __init__(self):
        self.events = queue.Queue()
        self.brain = Brain()
        skills.SETTINGS.update(location=SETTINGS["weather"]["location"] or None,
                               temperature_unit=SETTINGS["weather"]["temperature_unit"] or None,
                               alert=lambda text: self.events.put(("alert", text)))
        skills.load_custom(SETTINGS.get("commands"), HERE / "my_skills")
        self.window = make_window(on_typed=lambda t: self.events.put(("command", t)))
        self.ears = Transcriber(on_status=lambda s: self.events.put(("ears", s)))
        self.busy = False
        self.awake_shown = False
        self.follow_ups = 0
        if sys.platform == "darwin":
            try:  # an atom in the menu bar, with "Quit Osiris"
                import mac_overlay
                self.menu = mac_overlay.add_menu_bar_item(NAME, lambda: self.events.put(("quit", None)))
            except Exception as e:
                print("No menu bar item:", e, file=sys.stderr)

    def start(self):
        Listener(self.events).start()
        w = self.window
        w.set_state("idle")
        w.set_heard("")
        notes = config.problems + skills.addon_problems
        if not self.brain.ready:
            notes.append("No Claude API key found, so I'll only do built-in things. "
                         "(Or set provider = \"ollama\" in settings.toml.)")
        w.set_answer("Starting up…" + ("\n" + "\n".join(notes) if notes else ""))
        w.show()
        w.root.after(100, self._poll)
        w.root.mainloop()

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
            if not config.problems and not skills.addon_problems:
                w.set_answer(f"Ready! Say “{NAME}” any time.")
                w.hide_later(4)
        elif kind == "status":
            w.set_answer(value)
            w.show()
        elif kind == "ears":
            if value == "ready":
                print("Whisper speech model ready.")
            elif not self.busy:
                w.show()
                w.set_answer(value)
                w.hide_later(10)
        elif kind == "heard":
            # The audio of a request: write it down with Whisper (if it's ready).
            self.awake_shown = False
            if self.busy:
                return
            audio, vosk_text, had_name = value
            self.busy = True
            w.show()
            w.set_state("thinking")
            threading.Thread(target=self._transcribe_then_respond, args=(audio, vosk_text, had_name),
                             daemon=True).start()
        elif kind == "transcribed":
            w.set_heard(value)
            w.set_answer("")
        elif kind == "error":
            w.set_state("idle")
            w.set_answer(value)
            w.show()
            print(value, file=sys.stderr)
        elif kind == "wake":
            if self.busy or self.awake_shown:
                return
            self.follow_ups = 0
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
            text = value
            if not text.strip():
                # Nothing was really said (a false alarm, or just noise): stay quiet.
                self._handle("nothing", None)
                return
            self.busy = True
            w.show()
            w.set_heard(text)
            w.set_state("thinking")
            w.set_answer("")
            threading.Thread(target=self._respond, args=(text,), daemon=True).start()
        elif kind == "answer":
            w.set_state("speaking")
            w.set_answer(value or "Done.")
        elif kind == "done":
            self.busy = False
            self.follow_ups += 1
            if value and SETTINGS["speech"]["follow_up_seconds"] > 0 and self.follow_ups <= 3:
                # Keep listening a few seconds for a follow-up question
                # (a few times in a row at most, then say the name again).
                w.set_state("listening")
                self.awake_shown = True
                follow_up.set()
            else:
                w.set_state("idle")
                w.hide_later(None if value else 2)
        elif kind == "nothing":
            self.awake_shown = False
            if not self.busy:
                w.set_state("idle")
                w.set_heard("")
                w.set_answer("")
                w.hide_later(0.6)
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
            stop_talking()
            try:
                w.hide()
            finally:
                w.root.quit()

    def _announce(self, text):
        time.sleep(0.8)
        speak(text)
        self.events.put(("alert_done", None))

    def _transcribe_then_respond(self, audio, vosk_text, had_name):
        text = None
        whisper_listened = False
        if self.ears.ready and audio:
            try:
                text = self.ears.transcribe(audio)
                whisper_listened = True
            except Exception as e:
                print("Whisper error:", e, file=sys.stderr)
            if text and is_phantom(text, f"{NAME}. " + SETTINGS["speech"].get("hint", "")):
                text = None
            if text and had_name:
                text = strip_name(text)
        if not text and not whisper_listened:
            text = vosk_text  # fall back to the basic recognizer
        # If Whisper (the accurate one) heard nothing real, trust it: the basic
        # recognizer tends to turn background noise into words like "the".
        if not text or not text.strip():
            self.busy = False
            self.events.put(("command", ""))
            return
        self.events.put(("transcribed", text))
        self._respond(text)

    def _respond(self, text):
        low = text.lower()
        if wants_to_quit(low):
            self.events.put(("answer", "Goodbye!"))
            speak("Goodbye!")
            self.events.put(("quit", None))
            return
        if wants_to_dismiss(low):
            # "never mind", "go away", "stop listening": just hide, no reply.
            self.busy = False
            self.events.put(("nothing", None))
            return
        reply = None
        target = None if asks_which_ai(low) else wanted_ai(low)
        if target:
            self.brain.switch(target)
            reply = ("Switched to Claude." if target == "claude"
                     else f"Switched to Ollama. I'm using {SETTINGS['ai']['ollama_model']} on your Mac.")
        if asks_which_ai(low):
            reply = (f"I'm using Claude, the {SETTINGS['ai']['claude_model']} model, over the internet."
                     if self.brain.provider == "claude" else
                     f"I'm using Ollama, with the {SETTINGS['ai']['ollama_model']} model running on your Mac.")
        if reply is None:
            try:
                reply = skills.handle(text)
            except Exception as e:  # a skill broke: tell the user rather than freeze
                print("Skill error:", e, file=sys.stderr)
                reply = "Sorry, something went wrong doing that."
            if reply is None:
                self._ask_ai(text)
                return
            self.brain.remember(text, reply)
        self.events.put(("answer", reply))
        if reply:
            speak(reply)
        self.events.put(("done", reply))


    def _ask_ai(self, text):
        """Ask the AI, and start speaking (and showing) each sentence as soon as it's written."""
        lines = queue.Queue()
        voice = threading.Thread(target=speak_all, args=(iter(lines.get, None),), daemon=True)
        voice.start()
        said = []

        def on_sentence(sentence):
            said.append(sentence)
            self.events.put(("answer", " ".join(said)))
            lines.put(sentence)

        try:
            reply = self.brain.ask(text, on_sentence=on_sentence)
        except Exception as e:  # never leave Osiris stuck "thinking"
            print("AI error:", e, file=sys.stderr)
            reply = "Sorry, something went wrong."
            on_sentence(reply)
        lines.put(None)
        voice.join()
        self.events.put(("done", reply))


def _other_osiris_processes():
    try:
        out = subprocess.run(["pgrep", "-f", r"python[0-9.]* .*osiris\.py"],
                             capture_output=True, text=True).stdout
    except Exception:
        return []
    import os
    return [int(p) for p in out.split() if p.isdigit() and int(p) != os.getpid()]


def only_one_osiris():
    """Make sure only one Osiris runs. If an older one is already running (for
    example, started at login before you updated), close it and take over, so
    starting Osiris always gives you the newest version."""
    import fcntl
    import os
    import signal
    global _lock_file
    path = Path.home() / ".osiris.lock"
    _lock_file = open(path, "a+")
    for attempt in range(60):
        try:
            fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if attempt == 0:
                print(f"An older {NAME} is running. Closing it and starting this one instead…")
            try:
                _lock_file.seek(0)
                old = int(_lock_file.read().strip() or 0)
            except ValueError:
                old = 0
            olds = [old] if old else _other_osiris_processes()  # older versions didn't save their number
            for pid in olds:
                if pid == os.getpid():
                    continue
                try:
                    os.kill(pid, signal.SIGKILL if attempt >= 30 else signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            time.sleep(0.1)
    else:
        print(f"Couldn't close the older {NAME}. Say \"{NAME}, quit\" to stop it, then try again.")
        sys.exit(0)
    _lock_file.seek(0)
    _lock_file.truncate()
    _lock_file.write(str(os.getpid()))
    _lock_file.flush()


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
    import os
    os._exit(0)  # make sure nothing keeps running in the background after quitting
