"""Answer expense-tracker learning offers, portfolio loan offers (#482) and sheet updates from tappable commands (#723).

The model must never hold the call that turns an offer into a fact. A
/remember_<id>, /forget_<id>, /loan_<id>, /notloan_<id>, /sheet_<id> or
/nosheet_<id> message from the home chat is handled here, before the model sees it, by calling the tracker
with an HMAC the model cannot compute (it has no access to the bot token).

The wiki is the knowledge authority (#783), and the tracker only reads it. So
an answered /remember is also written here, as one exact-key row on the wiki's
merchant mapping page: the owner's signed tap is the approval, and no model is
involved. Every other chat-based wiki write stays closed (#460).

A /wallet_<id>_<n> message is the owner's choice on a wallet notification card.
It is signed the same way, and the kind of notification it taught is written as
one row on the wiki's wallet-notifications page.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

_COMMAND_RE = re.compile(r"^/(remember|forget|loan|notloan|sheet|nosheet)_([a-z0-9]{1,16})(@[A-Za-z0-9_]+)?\s*$")
_WALLET_RE = re.compile(r"^/wallet_([a-z0-9]{8})_(\d)(@[A-Za-z0-9_]+)?\s*$")
_WALLET_DEFAULT_URL = "http://expense-tracker:8080/notification/answer"
# Booking asks a model for the payee and category.
_WALLET_TIMEOUT_SECONDS = 300
_WALLET_PAGE = "entities/accounts/wallet-notifications.md"
_DEFAULT_URL = "http://expense-tracker:8080/learning/answer"
_LOAN_DEFAULT_URL = "http://portfolio-tracker:8081/loan/answer"
_SHEET_DEFAULT_URL = "http://portfolio-tracker:8081/sheet/answer"
_LOAN_ACTIONS = ("loan", "notloan")
_SHEET_ACTIONS = ("sheet", "nosheet")
_TIMEOUT_SECONDS = 15
# The tracker writes to Google and reads the cells back before it replies.
_SHEET_TIMEOUT_SECONDS = 120
_MAPPING_PAGE = "entities/accounts/merchant-payee-mappings.md"
_ROW_RE = re.compile(r"^\| `(?P<key>[^`]*)` \| (?P<payee>[^|]*?) \|(?: (?P<override>[^|]*?) \|)?(?: (?P<status>[^|]*?) \|)?")
# A category the tracker's fact readers would parse as another mapping.
_GRAMMAR_RE = re.compile(r"maps to|payee|category|belongs to", re.IGNORECASE)
# Table breakers, plus the words the tracker's SECRET_RE (wiki-knowledge.js) refuses to read back.
_UNSAFE_RE = re.compile(
    r"[|`\r\n]|password|passcode|passwd|\bpin\b|\bnric\b|\bdob\b|date of birth", re.IGNORECASE)
_MAX_CELL = 120
_SAVED = ("added", "replaced", "unchanged")
# ponytail: serialises taps in this process only; a wiki edit by Hermes in the same instant could
# be lost. Use a lock file shared with the wiki tools if that ever happens.
_WIKI_LOCK = threading.Lock()
_EXPIRED = "This offer has expired or was already answered."
_FAILED = "Something went wrong."


def _command_key(token: str) -> str:
    return hmac.new(token.encode(), b"learning-command", hashlib.sha256).hexdigest()


def sign(action: str, offer_id: str, token: str) -> str:
    """Hex HMAC-SHA256 over ``action:ID``, matching expense-tracker's learning-notify.js."""
    message = f"{action}:{offer_id.upper()}".encode()
    return hmac.new(_command_key(token).encode(), message, hashlib.sha256).hexdigest()


def _loan_command_key(token: str) -> str:
    return hmac.new(token.encode(), b"loan-command", hashlib.sha256).hexdigest()


def sign_loan(action: str, offer_id: str, token: str) -> str:
    """Hex HMAC-SHA256 over ``action:ID``, matching portfolio-tracker's loan-accounts.js (#482).

    Pinned vector: sign_loan("loan", "abc12345", "test-token") ==
    b8c7e3e4d8976c97c688b3851d4ed7ce0f287169ddbdd8bf652226aaee1f7e57.
    """
    message = f"{action}:{offer_id.upper()}".encode()
    return hmac.new(_loan_command_key(token).encode(), message, hashlib.sha256).hexdigest()


def _call_tracker(action: str, offer_id: str, token: str) -> tuple[int, dict]:
    timeout = _TIMEOUT_SECONDS
    if action in _SHEET_ACTIONS:  # signed like a loan answer; the action is part of the signature
        url = os.environ.get("SHEET_ANSWER_URL") or _SHEET_DEFAULT_URL
        signature_header = "X-Loan-Signature"
        signature = sign_loan(action, offer_id, token)
        timeout = _SHEET_TIMEOUT_SECONDS
    elif action in _LOAN_ACTIONS:
        url = os.environ.get("LOAN_ANSWER_URL") or _LOAN_DEFAULT_URL
        signature_header = "X-Loan-Signature"
        signature = sign_loan(action, offer_id, token)
    else:
        url = os.environ.get("LEARNING_ANSWER_URL") or _DEFAULT_URL
        signature_header = "X-Learning-Signature"
        signature = sign(action, offer_id, token)
    return _post(url, {"id": offer_id.upper(), "action": action}, signature_header, signature, timeout)


def _call_wallet(card_id: str, choice: int, token: str) -> tuple[int, dict]:
    return _post(os.environ.get("NOTIFICATION_ANSWER_URL") or _WALLET_DEFAULT_URL, {"id": card_id, "choice": choice},
                 "X-Learning-Signature", sign(f"wallet-{choice}", card_id, token), _WALLET_TIMEOUT_SECONDS)


def _post(url: str, body: dict, signature_header: str, signature: str, timeout: int) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            signature_header: signature,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}


def _safe_cell(value) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= _MAX_CELL and not _UNSAFE_RE.search(value)


def _write_wiki_mapping(descriptor, payee, category=None) -> str:
    """Add or replace one `descriptor` -> `payee` row, with the category in the
    override column when the offer carried one; returns what happened. Never raises.

    The same payee with no category keeps an override already on the row; a
    new payee with no category clears it.
    """
    if not (_safe_cell(descriptor) and _safe_cell(payee)):
        return "rejected"
    if category and (not _safe_cell(category) or _GRAMMAR_RE.search(category)):
        return "rejected"
    descriptor, payee, category = descriptor.strip(), payee.strip(), (category or "").strip()
    today = datetime.date.today().isoformat()
    root = Path(os.environ.get("WIKI_PATH") or "/opt/data/home/wiki")
    page = root / _MAPPING_PAGE
    row = f"| `{descriptor}` | {payee} | {category} | confirmed | owner-remember {today} |"
    try:
        with _WIKI_LOCK:
            if not page.is_file():
                return "missing"
            lines = page.read_text(encoding="utf-8").split("\n")
            outcome = "added"
            last_row = None
            in_mappings = False
            for i, line in enumerate(lines):
                if line.startswith("## "):
                    in_mappings = line[3:].strip().lower() == "mappings"
                match = _ROW_RE.match(line) if in_mappings else None
                if not match:
                    continue
                last_row = i
                if match["key"] == descriptor:
                    override = (match["override"] or "").strip()
                    active = (match["status"] or "").strip().lower() != "rejected"
                    if active and match["payee"].strip() == payee and category in ("", override):
                        return "unchanged"
                    lines[i], outcome = row, "replaced"
            if last_row is None:
                return "missing"
            if outcome == "added":
                lines.insert(last_row + 1, row)
            text = re.sub(r"^updated: .*$", f"updated: {today}", "\n".join(lines), count=1, flags=re.M)
            tmp = page.with_name(page.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, page)
    except Exception as error:  # noqa: BLE001 - the tap still gets an answer
        logger.warning("wiki remember write failed: %s", type(error).__name__)
        return "error"
    try:
        with open(root / "log.md", "a", encoding="utf-8") as handle:
            handle.write(
                f"\n## [{today}] remember | {descriptor} -> {payee}"
                f"{f', category {category}' if category else ''} ({outcome})\n"
                "- Written by the learning-commands plugin from the owner's /remember tap.\n"
            )
    except OSError as error:  # the row is saved; only its log line is missing
        logger.warning("wiki remember log failed: %s", type(error).__name__)
    return outcome


def _write_wallet_row(learn: dict) -> str:
    """Add or replace the row for one kind of notification; returns what happened. Never raises."""
    cells = [str(learn.get(k) or "").strip() for k in ("notification", "app", "action", "account", "other_account")]
    if not all(_safe_cell(c) for c in cells[:3]) or not all(_safe_cell(c) for c in cells[3:] if c):
        return "rejected"
    today = datetime.date.today().isoformat()
    root = Path(os.environ.get("WIKI_PATH") or "/opt/data/home/wiki")
    page = root / _WALLET_PAGE
    key = f"| `{cells[0]}` | {cells[1]} |"
    row = f"{key} {' | '.join(cells[2:])} | confirmed | owner-tap {today} |"
    try:
        with _WIKI_LOCK:
            if not page.is_file():
                return "missing"
            lines = page.read_text(encoding="utf-8").split("\n")
            header = next((i for i, line in enumerate(lines) if line.startswith("| Notification |")), None)
            if header is None:
                return "missing"
            end = header
            while end < len(lines) and lines[end].startswith("|"):
                end += 1
            same = next((i for i in range(header, end) if lines[i].startswith(key)), None)
            if same is None:
                lines.insert(end, row)
            else:
                lines[same] = row
            text = re.sub(r"^updated: .*$", f"updated: {today}", "\n".join(lines), count=1, flags=re.M)
            tmp = page.with_name(page.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, page)
    except Exception as error:  # noqa: BLE001 - the tap still gets an answer
        logger.warning("wiki wallet write failed: %s", type(error).__name__)
        return "error"
    outcome = "added" if same is None else "replaced"
    try:
        with open(root / "log.md", "a", encoding="utf-8") as handle:
            handle.write(f"\n## [{today}] wallet notification | {cells[0]} -> {cells[2]} ({outcome})\n"
                         "- Written by the learning-commands plugin from the owner's tap.\n")
    except OSError as error:  # the row is saved; only its log line is missing
        logger.warning("wiki wallet log failed: %s", type(error).__name__)
    return outcome


def _wallet_replies(command: str, status: int, body: dict, wiki: str) -> list[str]:
    result = body.get("status")
    if body.get("reason") == "expired":
        return [_EXPIRED]
    if body.get("replay"):
        return ["This card was already answered."]
    if body.get("reason") == "needs_reconciliation":
        return ["This payment was interrupted while being booked. Check Actual for it: it will not be tried again."]
    if status != 200 or result in (None, "failed", "invalid"):
        return [*(body.get("messages") or []), f"Nothing was booked. Send {command} to try again."]
    replies = list(body.get("messages") or [])
    if not replies:
        replies = ["Already booked, nothing added." if result == "duplicate" else "Nothing booked."]
    if body.get("learn"):
        replies.append("Learned: I will know this kind of notification next time." if wiki in _SAVED else
                       f"This kind could not be saved to the wiki ({wiki}), so I will ask again next time.")
    return replies


def _reply_text(status: int, body: dict, wiki: str = "") -> str:
    if status == 404 and body.get("reason") == "expired":
        return _EXPIRED
    if status != 200 or not body.get("ok"):
        return _FAILED
    if body.get("result") == "sheet-written":
        return f'Sheet updated: {body.get("cells")} cells written and checked.'
    if body.get("result") == "sheet-refused":
        return "Refused: the sheet was not changed."
    if body.get("result") == "sheet-failed":
        return f'Sheet update failed: {"; ".join(body.get("errors") or [])}'
    if body.get("result") in ("loan", "not-loan"):
        counted = body["result"] == "loan"
        return (
            f'{"Counted as a loan" if counted else "Not counted as a loan"}: "{body.get("name", "")}" '
            "from the next sync; wiki not updated: requires an agent:hermes board issue "
            "with source, what was checked live, and when"
        )
    descriptor, payee = body.get("descriptor", ""), body.get("payee", "")
    category = f', category {body["category"]}' if body.get("category") else ""
    if body.get("result") == "remembered":
        if wiki in _SAVED:
            return f'Remembered: "{descriptor}" is {payee}{category}'
        return (
            f'Not active yet: "{descriptor}" is {payee}{category} could not be saved to the wiki ({wiki}). '
            "It stays queued for the weekly wiki digest."
        )
    return f'Not remembered: "{descriptor}"'


def _is_home_chat(source) -> bool:
    platform = getattr(getattr(source, "platform", None), "value", None)
    # Dots has one user, the owner: the adapter admits only linked devices (client certificate at the edge).
    # Its offer cards send the command as the owner when Approve or Refuse is tapped.
    if platform == "dots":
        return str(getattr(source, "user_id", "")) == "owner"
    home = os.environ.get("TELEGRAM_HOME_CHANNEL", "")
    if platform != "telegram" or not home or str(getattr(source, "chat_id", "")) != home:
        return False
    # This hook runs before Hermes's own authorization, so check the sender too.
    allowed = {u.strip() for u in os.environ.get("TELEGRAM_ALLOWED_USERS", "").split(",") if u.strip()}
    return str(getattr(source, "user_id", "")) in allowed


async def _answer_wallet(match, source, gateway, token: str) -> None:
    card_id, choice = match.group(1), int(match.group(2))
    command = f"/wallet_{card_id}_{choice}"
    try:
        status, body = await asyncio.to_thread(_call_wallet, card_id, choice, token)
        wiki = ""
        if status == 200 and isinstance(body.get("learn"), dict) and not body.get("replay"):
            wiki = await asyncio.to_thread(_write_wallet_row, body["learn"])
        replies = _wallet_replies(command, status, body, wiki)
    except Exception as error:  # noqa: BLE001 - the user still gets an answer
        logger.warning("wallet answer failed: %s", type(error).__name__)
        replies = [f"No answer from the expense tracker. Send {command} to try again."]
    adapter = gateway._delivery_adapter_for(source)
    if adapter:
        for reply in replies:
            await adapter.send(source.chat_id, reply)


async def _on_pre_gateway_dispatch(event=None, gateway=None, **_kwargs):
    """Skip and answer a learning command; let every other message through. Never raises."""
    try:
        source = getattr(event, "source", None)
        text = getattr(event, "text", None)
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not token or not isinstance(text, str) or not _is_home_chat(source):
            return None
        wallet = _WALLET_RE.match(text)
        match = _COMMAND_RE.match(text)
        if not match and not wallet:
            return None
        if wallet:
            await _answer_wallet(wallet, source, gateway, token)
            return {"action": "skip", "reason": "learning-command"}
        action, offer_id = match.group(1), match.group(2)
        try:
            status, body = await asyncio.to_thread(_call_tracker, action, offer_id, token)
            wiki = ""
            if status == 200 and body.get("ok") and body.get("result") == "remembered":
                wiki = await asyncio.to_thread(
                    _write_wiki_mapping, body.get("descriptor"), body.get("payee"), body.get("category"))
            reply = _reply_text(status, body, wiki)
        except Exception as error:  # noqa: BLE001 - the user still gets an answer
            logger.warning("learning answer failed: %s", type(error).__name__)
            reply = _FAILED
        try:
            adapter = gateway._delivery_adapter_for(source)
            if adapter:
                await adapter.send(source.chat_id, reply)
        except Exception as error:  # noqa: BLE001
            logger.warning("learning reply failed: %s", type(error).__name__)
        return {"action": "skip", "reason": "learning-command"}
    except Exception as error:  # noqa: BLE001
        logger.warning("learning-commands hook error: %s", type(error).__name__)
        return None


def register(ctx):
    ctx.register_hook("pre_gateway_dispatch", _on_pre_gateway_dispatch)
