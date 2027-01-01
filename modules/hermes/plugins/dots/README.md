# Dots platform plugin

Gateway for the Dots Android app. Vendored from `server/hermes-plugin-dots` in
[Drevero/Dots-hermes](https://github.com/Drevero/Dots-hermes) at commit
`1463121defc959d27eeb0edaf5ff12642c11f18b`, licensed GPL-3.0. Update it by copying a reviewed
commit over these files and changing the hash above, then reapplying the local change below.

Local change: `DotsAdapter._attach_screen_supervisor` in `adapter.py` (marked "Friday patch") attaches
a CDP supervisor to Hermes' running browser when none is live, so the live screen and takeover work
with `browser_exec`. Attach failures are logged as a warning.

Local change: the live screen is shaped like the phone while the owner drives it, sends only changed
frames to the apps watching, and waits for apps that acknowledge frames (`screen_ack`). The same change
is in `server/hermes-plugin-dots` of darrencjh8/hermes-dots.

Local change: `DotsAdapter.send` shows an expense-tracker learning offer ("Tap /remember_<id> or
/forget_<id>") as an approval card, and `_on_approval` answers a `learn_<id>` card once by sending
`/remember_<id>` (Approve) or `/forget_<id>` (Refuse) as the owner, for the `learning-commands` plugin. It runs
that plugin's `pre_gateway_dispatch` hook itself, since a tap while Friday is mid-turn would
otherwise steer the running turn and the model would see the bare command.
A Muse purchase request from the `muse-requests` cron ("Tap /buy_<n> or /skip_<n>") becomes a
`muse_<n>` card the same way: Buy tells the agent, as the owner, to buy friday-persona issue `<n>`
with the shopping skill, and Refuse tells it to comment and close the issue. A sheet update from the
portfolio tracker ("Tap /sheet_<id> or /nosheet_<id>") becomes a `sheet_<id>` card that takes the
learning offer's route. Its lines above the last one, which start with the verdict, are the card's title,
because the app shows the title whole and cuts the text below it at four lines. All are marked "Friday patch".

Local change: after `welcome`, a reconnecting app also gets `approval_resolved` for the latest answered
approval cards at or before its `last_seq`. A card answered from its notification is updated in place,
so the replay skips it and the app would keep showing its buttons.

Local change: `DotsAdapter.send` shows an email-intake review request ("Book it with /replay_<id>_tx
... or ignore it.") as a `replay_<id>` choice card, and `_on_review` answers it once: Transaction,
Statement or Portfolio sends `/replay_<id>_<tx|stmt|pf>` as the owner for the `intake-commands`
plugin, running its hook the same way; Ignore sends nothing. Marked "Friday patch".

Local addition: a `notification` socket frame carries one payment notification from the phone (apps the
owner ticked in the app) to the expense tracker's signed `/process/notification`, and is answered with
`ok` once the tracker has it. Phone only. `DotsAdapter.send` shows the tracker's question ("Answer
/wallet_<id>: ...") as a `wallet_<id>` choice card, and `_on_wallet` answers it once by sending
`/wallet_<id>_<n>` as the owner for the `learning-commands` plugin.

Local addition: `vault_get`, `vault_add` and `vault_remove` socket frames manage Hermes' encrypted
autofill vault (the store behind `hermes vault`): logins, cards and addresses. Only the phone may use
them, never a paired browser; replies carry metadata only and no value is ever logged.

Local addition: `release_proxy.py` and the `/dots/releases/*` routes relay the private
`DOTS_UPDATE_REPO` release to the Android updater (master token). The desktop app (Windows) updates from
updates.fridayos.fyi/desktop/ (hermes-dots-desktop.yml's publish-updates job), not through here.

`pair_relay.py` and `/api/pair` (at the root: the apps keep only the relay address's origin) are the pairing relay the Windows app pairs through (it replaced
the retired dots-web container): the phone deposits credentials encrypted for the app's key, the app
reads them once; deposits live 120 s at most, in memory, and are capped.

Taken from hermes-dots #302 and #304: an `intent` frame with `agents` also routes a request to Muse, Claude or
Google, by the rules on the wiki page `concepts/default-agent-routing.md` (one `- **Agent:** rule` per line).
Without the page or without a rule for an agent, that agent is never picked.

Taken from hermes-dots #286: `activity_snapshot` carries `trackers` (what the `tracker` CLI lists), and a
`tracker_action` frame confirms, drops or ticks one. The app's Tracking page draws them.

Taken from hermes-dots (`tests/test_look_sync.py` there): the phone announces its mascot and colour (`look`, in `hello`
and as a frame); the last valid one is kept in `app_look`, sent in `welcome` and relayed to the other apps, so
Friday for Windows uses the colour set in the phone app. Only the phone may announce one.

It stays dormant until `DOTS_BIND` is set. There is no token: Cloudflare lets through dots.fridayos.fyi only a
device holding a client certificate that dots-link issued, and the tunnel is the only way in from outside this host.
A socket opened from inside the container (the agent's own tools) is refused. Browsers are refused unless
their origin is in the `DOTS_WEB_ORIGINS` deploy secret, and they need a web token the phone minted. `/dots/health` names
the answering profile (`agent_id`) only to a caller from outside the container. Every refused request is
logged with the address Tailscale saw (the last `X-Forwarded-For` entry), so probing shows in the logs.
No reply names the server software (`Server: dots`) or echoes a malformed request back, and a request
aiohttp cannot parse logs one line rather than a traceback.
See `docs/operations.md` for how the port is exposed.
