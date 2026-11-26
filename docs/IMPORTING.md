# Importing your existing digital life

Most of your voice already exists in your messages, posts and notes.
IDO.OS can import it from each platform's own "download your data" export.
Everything is processed on your own computer; nothing is uploaded.

## What is kept, and what is not

- **Only your own words.** Other people's messages, including in group
  chats, are never stored. That is their privacy, and they are not your voice.
- **From AI chats, only what you wrote.** An AI's replies, and any "memory"
  an AI keeps about you, are generated text and never enter your life record.
- **Everything arrives private.** Only you can see it until you publish a
  source or a single conversation to your family.
- **Your WhatsApp voice messages are preserved** as original recordings and
  marked as references for your voice.
- **Run it again any time.** A newer export only adds what is new. Note that
  a day already imported is not updated with messages added to that same day later.

## Getting each export

| Source | How to export | Then run |
|---|---|---|
| WhatsApp | In a chat: ⋯ / contact name → **Export chat** → *Attach media* (keeps your voice messages) | `ido import whatsapp "WhatsApp Chat - Noa.zip" --me "Ido"` |
| Facebook | Settings → *Your information* → **Download your information** → format **JSON** | `ido import facebook ~/facebook-export` and `ido import messenger ~/facebook-export --me "Ido Example"` |
| Instagram | Settings → *Your activity* → **Download your information** → **JSON** | `ido import instagram ~/instagram-export` (messages: `ido import messenger ... --me "<your name>"`) |
| X / Twitter | Settings → *Your account* → **Download an archive of your data** | `ido import twitter ~/twitter-archive` |
| ChatGPT | Settings → *Data controls* → **Export data** (unzip) | `ido import chatgpt conversations.json` |
| Claude | Settings → *Privacy* → **Export data** (unzip) | `ido import claude conversations.json` |
| Notes / diaries | A folder of `.txt` / `.md` files (a date like `2019-05-02` in the file name sets the date) | `ido import notes ~/my-diary` |

`--me` is your name exactly as it appears as the sender in that export.
WhatsApp date order (day/month or month/day) is detected automatically; if
needed, pass `--date-order dmy` or `--date-order mdy`.

Add your family first (`ido person add ...`). Conversations with them are
then linked to them, and chats with your children count toward each child's
relationship model.

## Reviewing and publishing

```bash
ido import status                          # what came in, from where, and who can see it
ido import conversations whatsapp          # conversations and how many days each covers
ido import publish whatsapp --chat "Noa"   # let the family see your chat with Noa
ido import publish facebook                # all your Facebook posts
ido import publish twitter --visibility never_disclose   # or hide something forever
```

## Discovering your style

```bash
ido import suggest
```

This lists short messages and phrases you repeat on many different days,
and the emoji you use most. They are only suggestions: you decide what is
really "you", and keep it with `ido trait add phrase "..."`.
