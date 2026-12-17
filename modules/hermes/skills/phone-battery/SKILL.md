---
name: phone-battery
description: Use for the user's phone battery questions, e.g. "what's my phone battery", "is the spare phone charging", "battery percentage".
version: 1.0.0
author: Hermes Agent
license: MIT-0
metadata:
  hermes:
    tags: [battery, phone, spare-phone]
---

# Phone battery

Only the user's spare phone reports its battery. Its battery app posts each reading to the `spare-phone-battery` receiver on the server, and the receiver keeps the last one.

- Read it: `curl -s http://spare-phone-battery:8765/battery`. The JSON has `level_pct`, `charging`, `temperature_c` and `timestamp` (when the phone sent it).
- Answer in one line: the level, whether it is charging, and how long ago it was reported. Say the reading is old when the timestamp is more than an hour back; the phone may be off or out of Wi-Fi.
- A 404 with "no report yet" means the phone has not reported since it was paired. A connection error means the receiver is unreachable; say so, do not guess a level.

His main phone (the Dots app) does not report its battery. When he asks about "my phone" without naming one, give the spare phone's reading and say it is the spare phone's.

The receiver already sends him a Dots message when the spare phone drops below its low-battery threshold, so do not set up a separate battery alert.
