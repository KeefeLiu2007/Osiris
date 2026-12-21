# Osiris

Osiris is a little voice assistant for your Mac, a bit like Siri.
Say **"Osiris"** and a glowing atom appears in the top-right corner of your screen. What you say and what Osiris answers appear as subtitles at the bottom of the screen.
Then ask it something:

| Kind | Try saying |
|---|---|
| Time | "What time is it?" · "What's the date?" |
| Timers and reminders | "Set a timer for 10 minutes" · "Remind me to call Mum in 20 minutes" · "Remind me at 6 pm to take the bins out" · "Set an alarm for 7 am" · "What timers do I have?" · "Cancel my timers" |
| Your Mac | "Volume up" · "Set the volume to 30" · "Mute" · "Brightness down" · "Lock the screen" · "Open Safari" |
| Music | "Pause" · "Play" · "Next song" · "What song is this?" · "Play Blinding Lights on Spotify" |
| Weather | "What's the weather?" · "Will it rain tomorrow?" · "Weather in Paris" |
| News | "What's the news?" · "News about football" |
| The web | "Search for chocolate cake recipes" · "Play lo-fi music" (opens YouTube) |
| Anything else | "Why is the sky blue?" · "Give me a 3-day workout plan". These are answered by Claude. |
| Stopping Osiris | "Osiris, quit", or click the ⚛ in the menu bar and choose **Quit Osiris** |
| Making it stop talking | Click the atom |
| Sending it away | "Never mind" or "Go away" |

You can say it all in one go ("Osiris, what time is it?") or say "Osiris", wait for the chime, and then ask.
**Follow-ups:** after Osiris answers, it keeps listening for a few seconds (the atom turns pink), so you can just ask "what about tomorrow?" or "tell me more" without saying its name again. It remembers the conversation for 30 minutes.
To type instead of talking, **click the atom** and a typing box appears above the subtitles. While Osiris is talking, clicking the atom makes it stop. Drag the atom to move it. (Prefer everything in one small window? Set `layout = "panel"` in `settings.toml`.)

Timers and reminders are saved, so they still go off if Osiris restarts. Your Mac needs to be awake, with Osiris running, for them to ring.

Listening happens **on your Mac**: your voice is never uploaded. A tiny recognizer listens for the wake word, and then **Whisper** (which copes well with accents) writes down your request. The first time, Whisper downloads its model (about 500 MB). Only the words of a question that Osiris can't answer itself are sent to Claude. Weather comes from Open-Meteo and news from Google News, both free with no sign-up.

---

## Setting it up (one time, about 10 minutes)

### Step 1: Install Python

Python is the programming language Osiris is written in.

1. Go to <https://www.python.org/downloads/macos/> and click the yellow **Download Python** button.
2. Open the downloaded file and click **Continue / Agree / Install** until it finishes.
3. When the installer finishes, a Finder window opens. You can close it.

### Step 2: Get Claude's API key

This is what lets Osiris answer general questions. It's pay-as-you-go (a short question costs a fraction of a cent).

1. Go to <https://console.anthropic.com> and sign up or log in.
2. Add some credit under **Billing** (the minimum is fine to start).
3. Go to **API Keys**, click **Create Key**, give it any name (like "Osiris"), and **copy** the key. It starts with `sk-ant-`.
4. Keep it secret, like a password. You'll paste it in Step 4.

(You can skip this step and use the free **Ollama** instead. See "Claude or Ollama?" below. Without either, Osiris still does all its built-in things, like timers, weather and music.)

### Step 3: Download Osiris

1. On this GitHub page, click the green **Code** button, then **Download ZIP**.
2. Open your **Downloads** folder and double-click the ZIP to unpack it. You get a folder called something like `Osiris-main`.
3. Move that folder somewhere you'll find it, like your **Documents** folder.

### Step 4: Run the setup

1. Open the **Terminal** app (press `Cmd + Space`, type `Terminal`, press Enter).
2. Type `cd ` (the letters c, d and a space), then **drag the Osiris folder** from Finder into the Terminal window, and press **Enter**.
3. Type this and press **Enter**:

   ```
   bash setup.sh
   ```

4. When it asks, paste your API key (`Cmd + V`) and press **Enter**. Nothing appears while you paste. That's normal, it's hidden for safety.
5. Wait until it says **All done!**

### Step 5: Start Osiris

In the same Terminal window, type:

```
bash start.sh
```

- The **first time**, it downloads the speech model (about 40 MB), so give it a minute.
- macOS will ask **"Terminal would like to access the microphone"**. Click **Allow**.
- When the window says **"Ready!"**, say **"Osiris"**.

Keep the Terminal window open while you use Osiris. To quit, click the Terminal window and press `Ctrl + C`.

### Step 6 (optional): Start Osiris automatically, without Terminal

In Terminal, in the Osiris folder, run:

```
bash autostart.sh on
```

This makes a small **Osiris** app (in your home folder's Applications folder) and adds it to your Login Items, so Osiris starts by itself every time you log in. There's no Terminal window and no Dock icon. Just say "Osiris".
- macOS will ask again whether **Osiris** can use the microphone. Click **Allow**.
- To stop it for now, say "Osiris, quit", or click the ⚛ in the menu bar and choose **Quit Osiris**. If it ever gets stuck, run `pkill -f osiris.py` in Terminal. To turn off starting at login, run `bash autostart.sh off`.

### Getting updates

When there's a new version, open Terminal and run these one at a time:

```
cd ~/path/to/Osiris          (or type cd, a space, and drag the Osiris folder in)
git pull
bash setup.sh
```

Then start it again (`bash start.sh`, or open the Osiris app). Starting Osiris automatically closes any older copy that's still running, so you always get the new version. If you use autostart, run `bash autostart.sh on` again after updating.

### Next time

Open Terminal, then type `cd `, drag the Osiris folder in, press Enter, and run `bash start.sh`.

---

## If something goes wrong

| Problem | Fix |
|---|---|
| Osiris never hears me | Open **System Settings → Privacy & Security → Microphone** and turn on **Terminal**. Then quit Terminal fully (`Cmd + Q`) and start again. |
| It hears me but doesn't wake up | Say "Osiris" clearly, then look at the grey text in the window to see what it heard. Add that word to `wake_words` in `settings.toml`. |
| It mishears what I ask | Osiris uses Whisper, which is good with accents. On Apple Silicon Macs (M1 and newer) it uses the big large-v3-turbo model, as long as you've run `bash setup.sh` since updating. Add names or words it keeps getting wrong to `hint` in `settings.toml`. |
| It pops up when nobody said its name | Osiris now goes back to sleep quietly if the full sentence turns out not to contain its name, or if nobody actually says anything. If it still wakes too often, remove sound-alikes such as `"cyrus"` from `wake_words` in `settings.toml`. |
| Answers are slow | Osiris starts speaking as soon as the first sentence is ready. For quicker answers from Claude, set `claude_model = "claude-haiku-5-5"` in `settings.toml`. With Ollama, a smaller model (like `gemma3:1b`) is quicker. |
| It keeps listening too long, or cuts me off | Change `stop_after_silence` in `settings.toml`. Lower means it answers sooner (try `0.5`), and higher gives you more time to pause (try `1.0`). |
| It wakes up by accident | Remove some of the sound-alike words from `wake_words` in `settings.toml`. |
| "Ollama isn't running" | Open the Ollama app. It needs to be running in the background. |
| Osiris won't start after I changed settings | It shows the mistake in its window. If you're stuck, delete `settings.toml` and a fresh one is made. |
| Brightness or "lock the screen" doesn't work | Osiris presses the keys for you, which needs permission. Open **System Settings → Privacy & Security → Accessibility** and turn on **Osiris** (or **Terminal** if you start it from Terminal). |
| Music control doesn't work | The first time, macOS asks whether Osiris can control Spotify or Music. Click **OK**. If you missed it: **System Settings → Privacy & Security → Automation**. |
| Weather is for the wrong town | Set `location = "Your Town"` under `[weather]` in `settings.toml`. |
| The autostarted Osiris doesn't hear me | Open **System Settings → Privacy & Security → Microphone** and turn on **Osiris**. If something else is wrong, the log is at `~/Library/Logs/Osiris.log`. |
| "Osiris is already running" | It's already on, maybe from autostart. Just say "Osiris". |
| "couldn't find a suitable Python" | Do Step 1 again, then run `bash setup.sh` again. |
| "My Claude API key doesn't seem to work" | Delete the hidden `.env` file in the Osiris folder (or run `rm .env` in Terminal from the Osiris folder), then run `bash setup.sh` again and paste a fresh key. |
| "out of credit" | Add credit at <https://console.anthropic.com> under Billing. |

## Making Osiris your own

Everything you'd want to change is in **`settings.toml`** in the Osiris folder: its name, wake word, personality, look and colours, voice, which AI it uses, and your own voice commands. No coding is needed.
For new abilities, you can write small Python add-ons in the `my_skills` folder.

**See [CUSTOMISING.md](CUSTOMISING.md) for a step-by-step guide.**

### Claude or Ollama?

Osiris can answer general questions with either:
- **Claude**: the smartest option. It needs an API key (Step 2) and costs fractions of a cent per question.
- **Ollama**: free and private, running on your own Mac. Install it from [ollama.com](https://ollama.com), then run `ollama pull gemma3:4b` in Terminal.

Switch any time by saying **"Osiris, switch to Ollama"** or **"Osiris, switch to Claude"**, or set `provider` in `settings.toml`.
