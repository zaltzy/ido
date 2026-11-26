# Using IDO.OS on an iPhone

IDO.OS has a phone-friendly web interface (`ido serve`). It's large text,
works in Safari, uses no JavaScript and no cloud, and can be added to your
Home Screen so it opens like an app.

There are two ways to run it. **Option A is recommended.**

## Option A — run it on a computer at home, use it from your iPhone

Your life record stays on a computer at home (Mac, Windows, Linux or a
Raspberry Pi), which is easier to back up than a phone. You and your family
use it from Safari on any iPhone connected to the same home Wi-Fi.

1. On the computer, install Python 3.11+ and IDO.OS (see the main README),
   then run `ido init ...` once.
2. Start it so phones can connect:
   ```bash
   ido serve --lan
   ```
   It prints an address such as `http://192.168.1.20:8765`.
3. On the iPhone, open that address in **Safari** and sign in.
4. Tap **Share → Add to Home Screen**. It now opens like an app.

The computer must be on and running `ido serve` while you use it. Only use
`--lan` on a home network you trust: the connection inside your Wi-Fi is
not encrypted.

## Option B — everything on the iPhone itself (a-Shell)

1. Install **a-Shell** (free) from the App Store.
2. Get the code onto the phone. On GitHub (signed in, in Safari), open the
   branch, tap **Code → Download ZIP**, then unzip it in the Files app into
   a-Shell's folder.
3. In a-Shell:
   ```bash
   cd ido-claude-ido-os-legacy-vision-7uhadm    # the unzipped folder
   python3 -m ido.cli init --name "Your Name" --birth 1980-03-14 --preferred "Ido" --language he
   python3 -m ido.cli serve
   ```
4. Switch to Safari and open `http://127.0.0.1:8765`.

**Known limits.** These have not been tested on a real iPhone:
- iOS may pause a-Shell a short while after you switch to Safari. If the page
  stops responding, switch back to a-Shell for a moment and try again.
- Encrypted backups need the `cryptography` package, which may not install in
  a-Shell. Everything else uses only built-in Python.
- If the phone is lost or wiped, a vault that exists only on it is gone.
  Copy the vault folder off the phone regularly.

## Tips

- **Dictate instead of typing.** Tap the microphone on the iPhone keyboard
  in any answer box. Your spoken words are saved as your own words.
- **Voice notes.** Record in the **Voice Memos** app, tap **Share → Save to
  Files**, then use **Add → Voice, video or photo** to upload it. The
  original file is kept exactly as recorded.
- **Video and photos.** The upload button lets you record a video or take a
  photo directly.
