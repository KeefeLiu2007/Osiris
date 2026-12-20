# Making Osiris your own

You can change almost everything about Osiris without knowing how to code, and the rest with a little Python.
There are three levels:

1. **Settings** (no coding). Name, wake word, look, colours, voice, personality, and which AI it uses.
2. **Your own commands** (no coding). "When I say X, do Y."
3. **Add-ons** (a little Python). Teach Osiris completely new tricks.

After changing anything, **restart Osiris**: say "Osiris, quit", then start it again (`bash start.sh`, or open the Osiris app).

---

## 1. Settings

Open `settings.toml` in the Osiris folder with any text editor, such as TextEdit or VS Code. It's created the first time Osiris runs.
Every setting has a note above it explaining what it does. The main ones:

| Setting | What it does |
|---|---|
| `[assistant] name` | What your assistant is called, for example `"Jarvis"`. |
| `wake_words` | What wakes it up. **If you rename it, change these too.** |
| `personality` | How it talks. Try "You are a pirate. Speak like one." |
| `[ai] provider` | `"claude"` (smartest, needs an API key) or `"ollama"` (free, runs on your Mac). |
| `[speech] speech_model` | Which Whisper model writes down what you say. `"auto"` (default) picks the best for your Mac: large-v3-turbo on Apple Silicon, `"small.en"` on Intel. You can also pick `"base.en"`, `"small.en"` or `"medium.en"`. |
| `[speech] stop_after_silence` | How long a pause (in seconds) means you've finished talking. Default 0.7. Lower it to make Osiris answer sooner, or raise it if it cuts you off. |
| `[speech] hint` | Names or words Whisper should expect, like your friends' names. |
| `[voice] name` / `rate` | Which voice it uses and how fast it talks. |
| `[look] subtitle_background` / `subtitle_shadow` | Put the subtitles in a dark box (`true`), or leave them as plain text with a faint shadow (default). |
| `[look] layout` | `"subtitles"` (just the floating atom, with words as subtitles at the bottom of the screen) or `"panel"` (the atom and the text together in one small window). |
| `[look] theme` | `"atom"`, `"orb"`, `"light"` or `"gold"`. |
| `[look.colours]` | Change any colour, such as the background or the atom's colour when listening. |
| `[weather] location` | Your town, if the automatic one is wrong. |

> **Tip:** if Osiris won't start after you've changed settings, it shows the mistake in its window. If you're stuck, delete `settings.toml`. A fresh one is made next time.

### Renaming your assistant (example: "Jarvis")

```toml
[assistant]
name = "Jarvis"
wake_words = ["jarvis", "jarvis's", "travis", "service"]
```

The speech recognizer only knows common English words, so unusual names get heard as something else.
Say the name a few times and look at the grey text in the window to see what it heard, then add those words to `wake_words`.
Short or very common words (like "hey") cause accidental wake-ups, so avoid them.

### Using Ollama instead of Claude (free and private)

[Ollama](https://ollama.com) runs an AI on your own Mac. It's free, works offline, and nothing leaves your computer. It's a bit less clever than Claude, and slower on older Macs.

1. Download and install Ollama from <https://ollama.com/download>, then open it.
2. In Terminal, run `ollama pull gemma3:4b`. This downloads the AI, about 3 GB.
3. Either set `provider = "ollama"` in `settings.toml`, or just say **"Osiris, switch to Ollama"**.

Say **"Osiris, switch to Claude"** to go back, and **"Osiris, which AI are you using?"** to check.
You can use any model from the [Ollama library](https://ollama.com/library). Change `ollama_model` to its name, and `ollama pull` it first.

---

## 2. Your own commands

At the bottom of `settings.toml` there are `[[commands]]` blocks. Each one is a new command:

```toml
[[commands]]
phrases = ["movie night", "film time"]     # say any of these...
app = "Netflix"                            # ...to open an app
open = "https://www.netflix.com"           # ...or a website or file
run = "osascript -e 'set volume output volume 60'"   # ...or a Terminal command
reply = "Enjoy the film! Popcorn time."    # ...and say something
```

You can use any mix of `reply`, `app`, `open` and `run`. Copy a block and change it to add more.
Your commands are checked first, so they can even replace built-in ones.

---

## 3. Add-ons (a little Python)

Every `.py` file in the `my_skills` folder is loaded when Osiris starts.
Each one has a `handle` function. Osiris gives it whatever you said. If it returns a sentence, Osiris says it. If it returns `None`, Osiris carries on as normal.

Look at `my_skills/coin_and_dice.py` for a working example. Here's another one:

```python
# my_skills/compliment.py
import random

def handle(text):
    if "say something nice" in text.lower():
        return random.choice([
            "You're doing great.",
            "Your code is getting better every day.",
            "I'm lucky to be your assistant.",
        ])
    return None
```

Save it, restart Osiris, and say "Osiris, say something nice".

Ideas to try next:
- Read your calendar or a to-do list from a file.
- Tell a random fact from a list.
- Control a smart light using its web address.
- Ask the AI yourself. Add-ons are normal Python, so they can use anything Python can.

Files whose names start with `_` are skipped. That's handy for drafts.
If an add-on has a mistake, Osiris tells you which file has the problem and keeps working.

---

## Going further: changing Osiris itself

All the code is yours to change. Here's what each file does:

| File | What's in it |
|---|---|
| `osiris.py` | Listening for the wake word, the pop-up window and its animation, and speaking. |
| `hearing.py` | Whisper, which writes down your requests accurately. |
| `skills.py` | The built-in abilities: timers, volume, music, weather, news, web searches, and your commands. |
| `brain.py` | Talking to Claude or Ollama. |
| `config.py` | Reading `settings.toml`. |
| `settings.example.toml` | The default settings. Don't edit this one (updates replace it). Edit `settings.toml`. |

If you break something, `git checkout -- filename` puts a file back the way it was, and `git pull` gets updates.
To keep your own changes safe, make your own copy of the project on GitHub with the **Fork** button.
