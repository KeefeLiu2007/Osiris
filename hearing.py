"""
Writing down what you say, accurately, with any accent, entirely on your Mac.

Two speech recognizers work together:
  * Vosk (tiny and fast) listens all the time for the wake word, and notices
    when you start and stop talking.
  * Whisper (bigger and much better with accents) then writes down exactly what
    you asked. It's free and runs on your Mac, and no audio leaves your computer.
"""

import difflib
import platform
import queue
import re
import sys
import threading

from config import SETTINGS

# The most accurate model that's still quick: a big Whisper made to run on
# Apple Silicon's graphics chip (M1, M2, M3, M4...). About 1.6 GB, downloaded once.
APPLE_MODEL = "mlx-community/whisper-large-v3-turbo"
OTHER_MODEL = "small.en"

# Things Whisper is known to "hear" in silence or background noise.
PHANTOMS = {
    "", "you", "thank you", "thanks", "thank you very much", "thanks for watching",
    "thank you for watching", "thank you so much for watching", "bye", "okay", "oh", "um", "uh",
    "please subscribe", "subtitles by the amaraorg community", "so", "hmm", "the end",
}  # for Intel Macs, which can't run the one above quickly


def apple_silicon():
    return sys.platform == "darwin" and platform.machine() == "arm64"


def choose_model():
    """Returns (engine, model). engine is "mlx" (Apple Silicon) or "faster" (anything)."""
    speech = SETTINGS["speech"]
    choice = str(speech.get("speech_model", "auto")).strip()
    legacy = str(speech.get("whisper_model", "")).strip()  # the old setting's name
    if choice == "auto" and legacy and legacy not in ("small.en", "auto"):
        choice = legacy
    if choice == "auto":
        if apple_silicon():
            try:
                import mlx_whisper  # noqa: F401
                return "mlx", APPLE_MODEL
            except ImportError:
                pass
        return "faster", OTHER_MODEL
    if choice.startswith("mlx-community/"):
        return "mlx", choice
    return "faster", choice


def _words(text):
    return re.sub(r"[^a-z' ]", " ", text.lower()).split()


def is_phantom(text, hint=""):
    """True if Whisper's text isn't a real request: a stock phrase it makes up in
    silence, or just words copied from its hint (like "Ollama, Claude, Spotify")."""
    words = _words(text)
    if not words or " ".join(words).replace("'", "") in PHANTOMS:
        return True
    hint_words = set(_words(hint)) | {"and", "a", "the", "or"}
    return all(w in hint_words for w in words)


class Transcriber:
    """Whisper speech-to-text. Loads in the background so Osiris starts quickly.
    All the work happens on one thread of its own (the Apple Silicon version needs that)."""

    def __init__(self, on_status):
        speech = SETTINGS["speech"]
        self.model = None
        self.loaded = False
        self.on_status = on_status
        self.engine, self.size = choose_model()
        self.jobs = queue.Queue()
        if speech.get("recognizer", "whisper") == "whisper":
            threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        if not self._load():
            return
        while True:
            audio, reply = self.jobs.get()
            try:
                reply.put(self._run(audio))
            except Exception as e:
                reply.put(e)

    def _load(self):
        try:
            if self.engine == "mlx":
                import mlx_whisper  # noqa: F401
            else:
                from faster_whisper import WhisperModel
        except ImportError:
            self.on_status("The accurate recognizer (Whisper) isn't installed, so I'm using the basic one. "
                           "Run: bash setup.sh")
            return False
        try:
            self.on_status(f"Getting the speech model ready ({self.size}). The first time, it downloads, "
                           "so give it a few minutes…")
            if self.engine == "faster":
                self.model = WhisperModel(self.size, device="cpu", compute_type="int8")
            import numpy as np
            self._run(np.zeros(16000, dtype=np.float32))  # warm up, so the first real request is quick
            self.loaded = True
            self.on_status("ready")
            return True
        except Exception as e:
            self.on_status(f"Couldn't load the Whisper speech model ({e}). Using the basic recognizer for now.")
            return False

    @property
    def ready(self):
        return self.loaded

    def _run(self, audio):
        name = SETTINGS["assistant"]["name"]
        # The hint helps Whisper spell your assistant's name and your own words right.
        hint = (f"{name}. " + SETTINGS["speech"].get("hint", "")).strip()
        if self.engine == "mlx":
            import mlx_whisper
            result = mlx_whisper.transcribe(
                audio, path_or_hf_repo=self.size, language="en", initial_prompt=hint,
                condition_on_previous_text=False, verbose=None,
            )
            segments = result.get("segments", [])
            text = " ".join(s["text"].strip() for s in segments if s.get("no_speech_prob", 0) < 0.6)
        else:
            segments, _ = self.model.transcribe(
                audio, language="en", beam_size=5, vad_filter=False,
                condition_on_previous_text=False, initial_prompt=hint,
            )
            text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6)
        text = text.strip()
        # Whisper sometimes "hears" the hint, or stock phrases from its training videos,
        # in near-silence. Those aren't requests.
        if is_phantom(text, hint):
            return None
        return text or None

    def transcribe(self, pcm16, sample_rate=16000):
        """pcm16: raw 16-bit mono audio. Returns the text, or None."""
        if not self.loaded or len(pcm16) < sample_rate * 2 * 0.3:
            return None
        import numpy as np
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        reply = queue.Queue()
        self.jobs.put((audio, reply))
        result = reply.get()
        if isinstance(result, Exception):
            raise result
        return result


def strip_name(text):
    """Remove the assistant's name from the start ("Osiris, what time is it" -> "what time is it")."""
    names = {w.lower() for w in SETTINGS["assistant"]["wake_words"]} | {SETTINGS["assistant"]["name"].lower()}
    words = text.split()
    for n in (2, 1):
        if len(words) >= n:
            head = re.sub(r"[^\w' ]", "", " ".join(words[:n]).lower()).strip()
            if head in names or any(difflib.SequenceMatcher(None, head, w).ratio() > 0.75 for w in names):
                return " ".join(words[n:]).lstrip(",.!? ")
    return text
