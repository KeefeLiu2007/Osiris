"""
Writing down what you say, accurately, with any accent, entirely on your Mac.

Two speech recognizers work together:
  * Vosk (tiny and fast) listens all the time for the wake word, and notices
    when you start and stop talking.
  * Whisper (bigger and much better with accents) then writes down exactly what
    you asked. It's free and runs on your Mac, and no audio leaves your computer.
"""

import difflib
import re
import threading

from config import SETTINGS


class Transcriber:
    """Whisper speech-to-text. Loads in the background so Osiris starts quickly."""

    def __init__(self, on_status):
        speech = SETTINGS["speech"]
        self.model = None
        self.size = speech.get("whisper_model", "small.en")
        self.on_status = on_status
        if speech.get("recognizer", "whisper") == "whisper":
            threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            self.on_status("The accurate recognizer (Whisper) isn't installed, so I'm using the basic one. "
                           "Run: bash setup.sh")
            return
        try:
            self.on_status(f"Getting the {self.size} speech model ready. The first time, it downloads, so give it a few minutes…")
            self.model = WhisperModel(self.size, device="cpu", compute_type="int8")
            self.on_status("ready")
        except Exception as e:
            self.on_status(f"Couldn't load the Whisper speech model ({e}). Using the basic recognizer for now.")

    @property
    def ready(self):
        return self.model is not None

    def transcribe(self, pcm16, sample_rate=16000):
        """pcm16: raw 16-bit mono audio. Returns the text, or None."""
        if not self.model or len(pcm16) < sample_rate * 2 * 0.3:
            return None
        import numpy as np
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        name = SETTINGS["assistant"]["name"]
        # The hint helps Whisper spell your assistant's name and your own words right.
        hint = f"{name}. " + SETTINGS["speech"].get("hint", "")
        segments, _ = self.model.transcribe(
            audio, language="en", beam_size=5, vad_filter=False,
            condition_on_previous_text=False, initial_prompt=hint.strip(),
        )
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
        return text or None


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
