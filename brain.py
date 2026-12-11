"""
The AI that answers general questions: Claude (online) or Ollama (on your Mac).
"""

import os
import re
import time
from datetime import datetime

from config import HERE, SETTINGS, remember_provider

VOICE_RULES = (
    "Your replies are read aloud by a text-to-speech voice, so never use markdown, "
    "bullet points, emoji, code blocks or URLs. Your input comes from speech "
    "recognition, so if a word looks wrong, guess what was meant from context."
)


def system_prompt():
    name = SETTINGS["assistant"]["name"]
    return f"Your name is {name}.\n{SETTINGS['assistant']['personality'].strip()}\n{VOICE_RULES}"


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

    @property
    def ready(self):
        return self.provider == "ollama" or self.claude is not None

    def switch(self, provider):
        if provider != self.provider:
            self.provider = provider
            self.messages = []  # each AI keeps its own conversation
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

    def ask(self, text):
        self._maybe_forget()
        # The time goes with each question (the system prompt never changes).
        stamp = datetime.now().strftime("%A %-d %B %Y, %-I:%M %p")
        self.messages.append({"role": "user", "content": f"[{stamp}] {text}"})
        try:
            if self.provider == "ollama":
                answer = self._ask_ollama()
            else:
                answer = self._ask_claude()
        except _Problem as p:
            self.messages.pop()
            return str(p)
        return answer or "Hmm, I don't have an answer for that."

    # -- Claude -----------------------------------------------------------------

    def _ask_claude(self):
        if not self.claude:
            raise _Problem("I don't have a Claude API key. Run setup again to add one, or say: switch to Ollama.")
        import anthropic
        try:
            response = self.claude.beta.messages.create(
                model=SETTINGS["ai"]["claude_model"],
                max_tokens=2000,
                system=system_prompt(),
                messages=self.messages,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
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

        if response.stop_reason == "refusal":
            self.messages = []
            return "Sorry, I can't help with that one."
        # Keep the full reply in the history so the conversation can continue.
        self.messages.append({"role": "assistant", "content": response.content})
        return " ".join(b.text for b in response.content if b.type == "text").strip()

    # -- Ollama -----------------------------------------------------------------

    def _ask_ollama(self):
        import httpx
        model = SETTINGS["ai"]["ollama_model"]
        url = SETTINGS["ai"]["ollama_url"].rstrip("/") + "/api/chat"
        history = [{"role": m["role"], "content": m["content"] if isinstance(m["content"], str) else ""}
                   for m in self.messages]
        try:
            r = httpx.post(url, timeout=120, json={
                "model": model,
                "stream": False,
                "messages": [{"role": "system", "content": system_prompt()}] + history,
            })
        except httpx.ConnectError:
            raise _Problem("Ollama isn't running. Open the Ollama app, then try again.")
        except httpx.TimeoutException:
            raise _Problem("Ollama took too long to answer. A smaller model might help.")
        if r.status_code == 404:
            raise _Problem(f"Ollama doesn't have the {model} model yet. In Terminal, run: ollama pull {model}")
        if r.status_code != 200:
            raise _Problem("Ollama had a problem answering that.")
        answer = _plain(r.json().get("message", {}).get("content", ""))
        self.messages.append({"role": "assistant", "content": answer})
        return answer


class _Problem(Exception):
    pass
