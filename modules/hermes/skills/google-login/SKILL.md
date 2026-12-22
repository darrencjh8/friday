---
name: google-login
description: Set up or renew access to the user's mail (read-only), calendar and tasks at Google. Use when he asks to log in to Google, or when a Google tool or a scheduled job reports an expired or missing login.
---

# Google login

Friday reaches Google only through Google's own MCP servers, on the user's OAuth client that is marked for AI agents. There are two kinds of login on that one client:

- **Yours**, one for each server: `gmail`, `google-calendar` and `google-tasks`. They serve the `mcp__gmail__*`, `mcp__google_calendar__*` and `mcp__google_tasks__*` tools.
- **The scripts'**, one login for all scheduled scripts (hourly tick, look-ahead, bill relay, wiki reminders, monthly clean-up, Gemini board).

Run a login only when the user asks to set up or renew Google access, or after something reports it expired and he agrees.

## Check first

- Yours: `hermes mcp test <name>` for each of the three servers.
- The scripts': `python3 /opt/data/scripts/google_mcp.py status` prints `logged in` or `not logged in`.

Renew only what is broken.

## Log in

No tunnel is needed. Each login prints a Google address; run it as a background process with a terminal, so that you can answer its prompt.

1. Start `hermes mcp login <name>`, or `python3 /opt/data/scripts/google_mcp.py login` for the scripts, and send the user the address it prints.
2. He opens it in a browser on any device, picks his account and allows every box. "Google hasn't verified this app" is expected, because it is his own personal app: Advanced, then "Go to ... (unsafe)".
3. The browser then fails to open a `127.0.0.1` address. That is expected. He copies the whole address from the address bar and pastes it to you; you give it to the waiting prompt. It works once and only for that login.
4. Check again as above. After a login of yours, the tools appear in a new session, or after `/reload-mcp`.

The access asked for is:

| Login | Access |
| --- | --- |
| `gmail` | read mail |
| `google-calendar` | see the list of calendars; see and edit events (editing and deleting tools are switched off in Hermes) |
| `google-tasks` | see and edit tasks |
| scripts | read mail, read events, see the list of calendars, see and edit tasks |

When the consent page asks for more than that, such as sending mail, he should cancel.

## Troubleshooting

- `redirect_uri_mismatch`: the OAuth client is not of the type "Desktop app". Only he can fix that, in the cloud console.
- A fresh login is refused with 401 or "invalid credentials": the OAuth client is probably not marked "Use this client for an AI-powered agent".
- 403 "API has not been used in project ... or it is disabled": the named MCP service is not enabled in his cloud project.
- Logins that expire after 7 days: the app is still in "Testing"; he publishes it in the cloud console under Audience.

## Safety

- `GOOGLE_MCP_CLIENT_ID` and `GOOGLE_MCP_CLIENT_SECRET` come from the container environment. Check only whether each is set; never print, log or copy either value.
- Never open, print, export or copy a token file or the OAuth config, and never ask for a code or address outside this flow.
- Never change anything in his cloud project.
