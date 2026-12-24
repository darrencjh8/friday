---
name: trackers
description: Keep the user's trackers (a trip, a renewal, a deadline, and the dated steps each one needs) through the tracker CLI. Use when he answers a tracker proposal or a step you raised, asks what you are tracking or keeping an eye on for him, asks you to track something, says a step is done, or asks why something coming up was missed or what you check ahead of time.
---

# Trackers

A tracker is one thing in his life with steps that must happen by a date. The daily `look-ahead` job (08:30) proposes them, the hourly `proactive-tick` raises a step when its time comes, and the Dots app shows them as the first row of the agent sheet, Tracking.

Where the look-ahead finds things: the next 90 days of his primary calendar and your Friday calendar, his open tasks due in that time on every task list, the wiki page `entities/accounts/important-dates.md`, your memory (mnemosyne_recall) and his chats from the last 14 days (session_search). The hourly tick reads only his primary calendar. Something kept anywhere else, or undated, is not seen; the exact inputs are in `scripts/look-ahead.py`. A goal he wants to reach over months is the `goals` skill instead.

- See them: `tracker list` (`--all` includes done and dropped).
- Add or extend: `tracker put` with one JSON object on stdin:
  `{"id": "kebab-case", "title": "...", "kind": "trip", "date": "YYYY-MM-DD", "end": "YYYY-MM-DD", "summary": "...", "steps": [{"id": "...", "title": "...", "detail": "...", "from": "YYYY-MM-DD", "due": "YYYY-MM-DD", "url": "https://official-page", "status": "done", "evidence": "..."}]}`
  Every step gets a date, done ones too, because the app sorts steps by date: `from` is when he can or should start, `due` is the last day, or the day it happens (a flight, a night's stay, a booking's date); dates can still be added to a done step; give `status` only for a step already done, with its evidence. Steps you leave out are kept.
- He says yes to a proposal, or asks you to track something himself: `tracker status <id> active`. He does not want it: `tracker status <id> dropped`.
- A step is finished: `tracker step <id> <step> done --evidence "<what shows it>"`. His word is evidence. Not needed: `dropped`.

## When he says yes to a step

Do what you offered: check it, prepare it, or fill in the form on the official site in your browser. Hand him the browser (`browser_request_takeover`) for a login, passport or card details, a payment, and the final submit. One yes covers that one step only. Mark it done only after you see the confirmation.

Never put passport, card or booking numbers in a tracker. If he tells you a lasting fact about himself that you were missing, offer to have it added to the wiki; never write the wiki from chat, except when the owner's own message in the Dots owner chat asks for it (rule in SOUL.md).
