"""
The AI that answers general questions: Claude (online) or Ollama (on your Mac).
"""

import os
import re
import time
from datetime import datetime

from config import HERE, SETTINGS, remember_provider

BUILT_IN_ABILITIES = """\
- Tell the time and date.
- Timers, alarms and reminders ("set a timer for 10 minutes", "set an alarm for 7 am",
  "remind me to call Mum in 20 minutes", "what timers do I have", "cancel my timers").
- Mac controls: volume up/down/set/mute, screen brightness up/down, lock the screen,
  open any app ("open Safari").
- Music in Spotify or Apple Music: play, pause, next, previous, "what song is this",
  "play <song> on Spotify".
- Weather ("what's the weather", "will it rain tomorrow", "weather in Paris") and
  news headlines ("what's the news", "news about football").
- Web and YouTube searches ("search for ...", "play ... on YouTube").
- Switch which AI answers ("switch to Claude" / "switch to Ollama"), and quit ("{name}, quit").
"""


def _custom_abilities():
    import skills
    lines = []
    for phrases, command in skills.custom_commands:
        said = " / ".join('"' + " ".join(p) + '"' for p in phrases)
        lines.append(f"- {said}: a custom command the user set up in settings.toml.")
    for module in skills.addons:
        doc = (module.__doc__ or "").strip().splitlines()
        lines.append(f"- Add-on '{module.__name__.split('.')[-1]}': {doc[0] if doc else 'a custom add-on'}")
    return "\n".join(lines)


def system_prompt(provider):
    """Everything the AI needs to know about itself. Built the same way every time,
    so the conversation history stays valid."""
    name = SETTINGS["assistant"]["name"]
    if provider == "ollama":
        engine = (f"Your answers are written by the {SETTINGS['ai']['ollama_model']} model, running locally "
                  "on the user's Mac through Ollama. You are NOT Claude.")
        acting = ("You cannot carry out actions yourself. If the user asks for one of the abilities above "
                  "in a way that wasn't recognised, tell them the exact phrase to say.")
    else:
        engine = (f"Your answers are written by Claude ({SETTINGS['ai']['claude_model']}), made by Anthropic, "
                  "over the internet. You are NOT running on Ollama.")
        acting = ("To carry out one of the abilities above, call the osiris_command tool with a short, plain "
                  "English command in the style of the examples (for example \"set a timer for 10 minutes\" "
                  "or \"volume up\"), then tell the user what happened.")
    location = SETTINGS["weather"].get("location") or "worked out from the internet connection when needed"
    custom = _custom_abilities()
    return f"""Your name is {name}. You are a voice assistant app running on the user's MacBook.
The user wakes you by saying "{name}". Your words are spoken aloud by the Mac's voice and also shown as
short subtitles at the bottom of the screen, so keep replies to one to three short sentences, and
never use markdown, lists, emoji, code or URLs. The user's words come from speech recognition, so if
a word looks wrong, guess what was meant.

{SETTINGS['assistant']['personality'].strip()}

How you work: {engine} If asked which AI or model you are, say exactly that. The user can switch by
saying "{name}, switch to Claude" or "{name}, switch to Ollama". The user's location is {location}.
Each message ends with a background note giving the current date and time. Use it only when the
question needs it. Never read it out, never start a reply with the date or time, and never copy
the note's format.

What the {name} app can do by itself:
{BUILT_IN_ABILITIES.format(name=name)}{custom}

{acting} Be honest about your limits: if something isn't on this list and you can't simply answer it
from knowledge, say you can't do that yet instead of pretending. Never claim to have done something
you didn't do. You can't see the screen, read files, send messages or browse the web."""


COMMAND_TOOL = {
    "name": "osiris_command",
    "description": ("Carry out one of the app's built-in abilities (timers, alarms, reminders, volume, "
                    "brightness, lock screen, open apps, music, weather, news, web search) or a custom "
                    "command. Returns what the app did or said."),
    "input_schema": {
        "type": "object",
        "properties": {"command": {"type": "string",
                                   "description": "A short plain-English command, e.g. 'set a timer for 5 minutes'"}},
        "required": ["command"],
        "additionalProperties": False,
    },
    "strict": True,
}


def run_command(command):
    import skills
    try:
        result = skills.handle(command)
    except Exception as e:
        return f"Error: {e}"
    if result is None:
        return "No built-in ability matched that command. Tell the user you can't do that yet."
    return result or "Done."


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


NOTE = "\n\n(Background note, not to be read out: it is now {stamp}.)"
_NOTE_RE = re.compile(r"\n\n\(Background note, not to be read out: [^)]*\)$")


def _strip_date(text):
    """Safety net: drop a date or time that the AI echoed at the start of its reply."""
    text = re.sub(r"^\s*[\[(][^\])]{0,60}\b(19|20)\d\d\b[^\])]{0,30}[\])]\s*", "", text)
    return re.sub(r"^\s*\(?Background note[^)]*\)?\s*", "", text)


class _Sentences:
    """Collects the reply as it streams in and hands it over a sentence at a time,
    so Osiris can start speaking before the whole answer is written."""

    def __init__(self, on_sentence):
        self.on_sentence = on_sentence
        self.buffer = ""
        self.started = False
        self.said = []

    def feed(self, chunk):
        self.buffer += chunk
        while True:
            m = re.search(r"[.!?…](?=\s)|\n", self.buffer)
            if not m:
                return
            self._send(self.buffer[:m.end()])
            self.buffer = self.buffer[m.end():]

    def flush(self):
        self._send(self.buffer)
        self.buffer = ""

    def _send(self, piece):
        if not self.started:
            stripped = _strip_date(piece)
            if piece.strip() and not stripped.strip():
                return  # the whole piece was just an echoed date
            piece = stripped
        piece = _plain(piece)
        if piece:
            self.started = True
            self.said.append(piece)
            if self.on_sentence:
                self.on_sentence(piece)

    @property
    def text(self):
        return " ".join(self.said)


def _plain(text):
    """Remove markdown that would sound odd when read aloud."""
    text = re.sub(r"[*_#`>]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


class Brain:
    def __init__(self):
        self.provider = SETTINGS["ai"]["provider"]
        self.messages = []
        self.last_used = 0.0
        self.claude = None
        key = load_api_key()
        if key:
            import anthropic
            self.claude = anthropic.Anthropic(api_key=key)
        self.warm_up()

    @property
    def ready(self):
        return self.provider == "ollama" or self.claude is not None

    def switch(self, provider):
        if provider != self.provider:
            self.provider = provider
            self.messages = []  # each AI keeps its own conversation
            self.warm_up()
        remember_provider(provider)

    def _maybe_forget(self):
        if time.time() - self.last_used > SETTINGS["memory"]["forget_after_minutes"] * 60 or len(self.messages) > 60:
            self.messages = []
        self.last_used = time.time()

    def remember(self, text, reply):
        """Note things Osiris did by itself, so follow-up questions make sense."""
        if not reply or not self.ready:
            return
        self._maybe_forget()
        if self.messages and self.messages[-1]["role"] == "user":
            return
        self.messages.append({"role": "user", "content": text})
        self.messages.append({"role": "assistant", "content": reply})

    def ask(self, text, on_sentence=None):
        """Answer a question. If on_sentence is given, it's called with each sentence
        as soon as it's ready (everything in the answer goes through it)."""
        self._maybe_forget()
        start = len(self.messages)
        # The time goes at the end of each question (the system prompt never changes),
        # worded so the AI doesn't read it out.
        stamp = datetime.now().strftime("%A %-d %B %Y, %-I:%M %p")
        self.messages.append({"role": "user", "content": text + NOTE.format(stamp=stamp)})
        out = _Sentences(on_sentence)
        try:
            if self.provider == "ollama":
                self._ask_ollama(out)
            else:
                self._ask_claude(out)
        except _Problem as p:
            del self.messages[start:]
            out.flush()
            out._send(str(p))
            return out.text
        out.flush()
        if not out.text:
            out._send("Hmm, I don't have an answer for that.")
        return out.text

    def warm_up(self):
        """Load the Ollama model in the background now, so the first answer is quick."""
        if self.provider != "ollama":
            return
        import threading

        def go():
            import httpx
            try:
                httpx.post(SETTINGS["ai"]["ollama_url"].rstrip("/") + "/api/chat", timeout=120, json={
                    "model": SETTINGS["ai"]["ollama_model"], "messages": [], "keep_alive": "30m"})
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()

    # -- Claude -----------------------------------------------------------------

    def _ask_claude(self, out):
        if not self.claude:
            raise _Problem("I don't have a Claude API key. Run setup again to add one, or say: switch to Ollama.")
        import anthropic
        for _ in range(5):  # a few rounds, in case Claude runs commands along the way
            try:
                with self.claude.beta.messages.stream(
                    model=SETTINGS["ai"]["claude_model"],
                    max_tokens=2000,
                    system=system_prompt("claude"),
                    messages=self.messages,
                    tools=[COMMAND_TOOL],
                    output_config={"effort": "low"},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    for chunk in stream.text_stream:
                        out.feed(chunk)
                    response = stream.get_final_message()
            except anthropic.AuthenticationError:
                raise _Problem("My Claude API key doesn't seem to work. Please check the key in the dot env file.")
            except anthropic.RateLimitError:
                raise _Problem("Claude is busy right now. Please try again in a moment.")
            except anthropic.APIStatusError as e:
                if "credit" in str(e).lower() or "billing" in str(e).lower():
                    raise _Problem("Your Claude account is out of credit. You can add some at console dot anthropic dot com.")
                raise _Problem("Claude had a problem answering that. Please try again.")
            except anthropic.APIConnectionError:
                raise _Problem("I can't reach the internet right now.")
            out.flush()

            if response.stop_reason == "refusal":
                self.messages = []
                out._send("Sorry, I can't help with that one.")
                return
            # Keep the full reply in the history so the conversation can continue.
            self.messages.append({"role": "assistant", "content": response.content})
            calls = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not calls:
                return
            results = []
            for call in calls:
                command = call.input.get("command", "") if isinstance(call.input, dict) else ""
                print(f"Claude ran: {command}")
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": run_command(command)})
            self.messages.append({"role": "user", "content": results})
        out._send("Sorry, that took too many steps.")

    # -- Ollama -----------------------------------------------------------------

    def _ask_ollama(self, out):
        import json
        import httpx
        model = SETTINGS["ai"]["ollama_model"]
        url = SETTINGS["ai"]["ollama_url"].rstrip("/") + "/api/chat"
        history = []
        for i, m in enumerate(self.messages):
            content = m["content"] if isinstance(m["content"], str) else ""
            if i < len(self.messages) - 1:
                content = _NOTE_RE.sub("", content)  # only the newest question needs the time
            history.append({"role": m["role"], "content": content})
        try:
            with httpx.stream("POST", url, timeout=httpx.Timeout(120, connect=5), json={
                "model": model,
                "stream": True,
                "keep_alive": "30m",  # keep the model loaded so the next answer is quick
                "messages": [{"role": "system", "content": system_prompt("ollama")}] + history,
            }) as r:
                if r.status_code == 404:
                    raise _Problem(f"Ollama doesn't have the {model} model yet. In Terminal, run: ollama pull {model}")
                if r.status_code != 200:
                    raise _Problem("Ollama had a problem answering that.")
                for line in r.iter_lines():
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    out.feed(part.get("message", {}).get("content", ""))
                    if part.get("done"):
                        break
        except httpx.ConnectError:
            raise _Problem("Ollama isn't running. Open the Ollama app, then try again.")
        except httpx.TimeoutException:
            raise _Problem("Ollama took too long to answer. A smaller model might help.")
        out.flush()
        self.messages.append({"role": "assistant", "content": out.text})


class _Problem(Exception):
    pass
