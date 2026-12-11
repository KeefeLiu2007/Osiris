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
import urllib.parse
from datetime import datetime
from pathlib import Path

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

VOICE = None             # e.g. "Samantha" or "Daniel". None = your Mac's default voice.
HIDE_AFTER_SECONDS = 8   # how long the window stays after Osiris answers
LISTEN_SECONDS = 8       # how long Osiris waits for your request after you say its name
CLAUDE_MODEL = "claude-opus-5-5"
FORGET_AFTER_MINUTES = 5  # Osiris forgets the chat after this many quiet minutes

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


def speak(text):
    """Say text out loud with the Mac's built-in voice (blocks until done)."""
    speaking.set()
    try:
        cmd = ["say"]
        if VOICE:
            cmd += ["-v", VOICE]
        subprocess.run(cmd + [text], check=False)
    finally:
        time.sleep(0.3)
        speaking.clear()


def chime():
    subprocess.Popen(["afplay", "/System/Library/Sounds/Tink.aiff"])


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

    def ask(self, text):
        if not self.client:
            return ("I can only do simple things right now, like telling the time "
                    "or opening apps. Add a Claude API key to make me smarter.")
        import anthropic

        # Start a fresh conversation after a quiet spell, or when it gets long.
        if time.time() - self.last_used > FORGET_AFTER_MINUTES * 60 or len(self.messages) > 40:
            self.messages = []
        self.last_used = time.time()

        self.messages.append({"role": "user", "content": text})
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
# Built-in commands (no internet or AI needed)
# ---------------------------------------------------------------------------

def handle_builtin(text):
    """Return (reply, action) for things Osiris can do itself, or None."""
    t = text.lower().strip()

    if re.fullmatch(r"(oh )?(never mind|nevermind|cancel|nothing|go away|goodbye|bye|stop)", t):
        return "Okay.", None

    if re.search(r"\bwhat('s| is)? (the )?time\b|\bwhat time is it\b", t):
        return datetime.now().strftime("It's %-I:%M %p."), None

    if re.search(r"\b(what('s| is)? (the |today's )?date|what day is (it|today))\b", t):
        return datetime.now().strftime("Today is %A, %B %-d."), None

    m = re.match(r"^(?:please )?(?:open|launch|start)\s+(?:up\s+)?(?:the\s+)?(.+?)(?:\s+app)?$", t)
    if m:
        app = m.group(1).strip()
        result = subprocess.run(["open", "-a", app], capture_output=True)
        if result.returncode == 0:
            return f"Opening {app}.", None
        return f"I couldn't find an app called {app}.", None

    m = re.match(r"^(?:search|google|look up)(?: the web)?(?: for)?\s+(.+)$", t)
    if m:
        query = m.group(1)
        subprocess.run(["open", "https://www.google.com/search?q=" + urllib.parse.quote(query)])
        return f"Here's what I found for {query}.", None

    m = re.match(r"^(?:play)\s+(.+?)(?: on youtube)?$", t)
    if m:
        query = m.group(1)
        subprocess.run(["open", "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)])
        return f"Searching YouTube for {query}.", None

    if re.search(r"\b(who|what) are you\b|\byour name\b", t):
        return "I'm Osiris, your Mac's voice assistant.", None

    return None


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

BG = "#1c1c2e"
FG = "#f2f2f7"
ACCENT = "#7b61ff"
DIM = "#9a9ab0"


class Window:
    """A small always-on-top window in the top-right corner of the screen."""

    def __init__(self, on_typed):
        self.root = tk.Tk()
        self.root.title("Osiris")
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", True)
        self.root.resizable(False, False)
        self.on_typed = on_typed
        self.hide_job = None

        w, h = 380, 210
        x = self.root.winfo_screenwidth() - w - 20
        self.root.geometry(f"{w}x{h}+{x}+40")

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=16, pady=(14, 4))
        self.orb = tk.Canvas(top, width=22, height=22, bg=BG, highlightthickness=0)
        self.orb_id = self.orb.create_oval(2, 2, 20, 20, fill=ACCENT, outline="")
        self.orb.pack(side="left")
        tk.Label(top, text="Osiris", fg=FG, bg=BG, font=("Helvetica", 18, "bold")).pack(side="left", padx=8)
        self.status = tk.Label(top, text="", fg=DIM, bg=BG, font=("Helvetica", 12))
        self.status.pack(side="right")

        self.heard = tk.Label(self.root, text="", fg=DIM, bg=BG, font=("Helvetica", 13, "italic"),
                              wraplength=340, justify="left", anchor="w")
        self.heard.pack(fill="x", padx=16)
        self.answer = tk.Label(self.root, text="", fg=FG, bg=BG, font=("Helvetica", 15),
                               wraplength=340, justify="left", anchor="nw")
        self.answer.pack(fill="both", expand=True, padx=16, pady=4)

        self.entry = tk.Entry(self.root, bg="#2c2c44", fg=FG, insertbackground=FG,
                              relief="flat", font=("Helvetica", 13))
        self.entry.pack(fill="x", padx=16, pady=(0, 14), ipady=4)
        self.entry.insert(0, "")
        self.entry.bind("<Return>", self._typed)
        self.entry.bind("<FocusIn>", lambda e: self._cancel_hide())

        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.pulse_on = False

    def _typed(self, _event):
        text = self.entry.get().strip()
        self.entry.delete(0, "end")
        if text:
            self.on_typed(text)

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

    def hide_later(self, seconds=HIDE_AFTER_SECONDS):
        self._cancel_hide()
        self.hide_job = self.root.after(int(seconds * 1000), self.hide)

    def set_state(self, state):
        colours = {"listening": "#ff5c8a", "thinking": "#ffb020", "speaking": ACCENT, "idle": DIM}
        labels = {"listening": "Listening…", "thinking": "Thinking…", "speaking": "", "idle": ""}
        self.orb.itemconfig(self.orb_id, fill=colours.get(state, ACCENT))
        self.status.config(text=labels.get(state, ""))

    def set_heard(self, text):
        self.heard.config(text=f"“{text}”" if text else "")

    def set_answer(self, text):
        self.answer.config(text=text)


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
                if data is None and not awake:
                    continue

                if awake and time.time() - awake_since > LISTEN_SECONDS:
                    # Nobody said anything after the wake word.
                    final = json.loads(rec.FinalResult()).get("text", "")
                    rec = new_recognizer()
                    awake = False
                    self.events.put(("command", final))
                    continue
                if data is None:
                    continue

                if rec.AcceptWaveform(data):
                    text = json.loads(rec.Result()).get("text", "")
                    if not text:
                        continue
                    if awake:
                        awake = False
                        rec = new_recognizer()
                        self.events.put(("command", text))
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
            w.set_answer(value)
        elif kind == "done":
            self.busy = False
            w.set_state("idle")
            w.hide_later()

    def _respond(self, text):
        builtin = handle_builtin(text)
        reply = builtin[0] if builtin else self.brain.ask(text)
        self.events.put(("answer", reply))
        speak(reply)
        self.events.put(("done", None))


if __name__ == "__main__":
    try:
        Osiris().start()
    except KeyboardInterrupt:
        print("\nBye!")
