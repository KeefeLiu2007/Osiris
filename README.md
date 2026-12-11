# Osiris

Osiris is a little voice assistant for your Mac, a bit like Siri.
Say **"Osiris"** and a small window pops up in the top-right corner of your screen.
Then ask it something:

- "What time is it?" / "What's the date?"
- "Open Safari" / "Open Spotify"
- "Search for chocolate cake recipes"
- "Play lo-fi music" (opens a YouTube search)
- Anything else, like "Why is the sky blue?" or "Give me a 3-day workout plan". These are answered by Claude.

You can say it all in one go ("Osiris, what time is it?") or say "Osiris", wait for the chime, and then ask.
You can also type into the box at the bottom of the window. Drag the window to move it, and press Esc or click ✕ to hide it.

Listening happens **on your Mac**: your voice is never uploaded. Only the words of a question that Osiris can't answer itself are sent to Claude.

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

(You can skip this step. Osiris will still tell the time, open apps and search the web.)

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

### Getting updates

When there's a new version, open Terminal in the Osiris folder and run `git pull` (or download the ZIP again), then `bash start.sh`.

### Next time

Open Terminal, then type `cd `, drag the Osiris folder in, press Enter, and run `bash start.sh`.

---

## If something goes wrong

| Problem | Fix |
|---|---|
| Osiris never hears me | Open **System Settings → Privacy & Security → Microphone** and turn on **Terminal**. Then quit Terminal fully (`Cmd + Q`) and start again. |
| It hears me but doesn't wake up | Say "Osiris" clearly, then look at the grey text in the window to see what it heard. Add that word to `WAKE_WORDS` near the top of `osiris.py`. |
| It wakes up by accident | Remove some of the sound-alike words from `WAKE_WORDS` in `osiris.py`. |
| "couldn't find a suitable Python" | Do Step 1 again, then run `bash setup.sh` again. |
| "My Claude API key doesn't seem to work" | Delete the hidden `.env` file in the Osiris folder (or run `rm .env` in Terminal from the Osiris folder), then run `bash setup.sh` again and paste a fresh key. |
| "out of credit" | Add credit at <https://console.anthropic.com> under Billing. |

## Changing how Osiris behaves

Open `osiris.py` in any text editor (TextEdit works). The settings are near the top:

- `THEME`: the look of the window. `"atom"` (glowing atom with orbiting electrons, the default), `"orb"` (plain glowing orb), `"light"` (clean white) or `"gold"` (black and gold with an Egyptian eye).
- `VOICE`: the voice it talks with. Leave it as `None` and Osiris picks the nicest English voice on your Mac. For a much more natural voice, open **System Settings → Accessibility → Spoken Content → System Voice → Manage Voices…**, download a voice marked **Premium** or **Enhanced** (for example "Ava (Premium)"), and restart Osiris.
- `FRAMELESS`: set to `False` if you can't type into the window. That brings back the normal title bar.
- `HIDE_AFTER_SECONDS`: how long the window stays after answering.
- `WAKE_WORDS`: what wakes it up.
- `SYSTEM_PROMPT`: Osiris's personality.
