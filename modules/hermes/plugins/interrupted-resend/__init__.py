"""One-tap resend for a request a gateway restart interrupted (friday-os#119).

An authorized chat request is recorded when it arrives and stamped with its
session when the turn starts. If the gateway restarts mid-turn, the record
survives in $HERMES_HOME/pending-resend.json; on the next boot the
originating chat gets a notice quoting the original request with a Resend /
Discard action. Nothing runs automatically: the preserved request runs only
when its sender taps Resend, exactly once (claim-before-rewrite under a lock).

Direct API callers get the same marker: an api_server turn interrupted by a
restart leaves a record with platform="api_server" and state="interrupted" in
that file, which a delegating agent with host access can read and re-issue
itself. No notice is sent for api_server and there is no resend command.

Limits (ponytail): text only (voice/photo/thread context beyond Slack
thread_id is not preserved); steered follow-ups mid-turn are not recorded
(the busy path skips pre_gateway_dispatch); queued-but-never-started requests
are dropped at boot scan (upstream admission replay owns them); at most 20
chat + 20 api records. Single gateway process assumed for the in-process
lock; notified is claimed under the lock before any send so a second process
cannot double-send. Notice messages themselves are not edited/deleted after
resend or discard — the record is what disappears.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import string
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

_BOOT = uuid.uuid4().hex
_LOCK = threading.Lock()
_CHAT_PLATFORMS = ("telegram", "slack", "dots")
_CAP = 20
_COMMAND_RE = re.compile(r"^/(resend|discard)_([a-z0-9]{8})(@[A-Za-z0-9_]+)?\s*$")
_SLACK_COMMAND_RE = re.compile(r"^(resend|discard) ([a-z0-9]{8})\s*$")
_EXPIRED = "That interrupted request has already been answered or has expired."


def _store_path() -> Path:
    override = os.environ.get("INTERRUPTED_RESEND_STORE")
    if override:
        return Path(override)
    return Path(os.environ.get("HERMES_HOME", "/opt/data")) / "pending-resend.json"


def _load() -> list:
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001 - missing/corrupt store means no records
        return []


def _save(records: list) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(records, handle)
    os.replace(tmp, path)


def _authorized(platform: str, user_id: str) -> bool:
    """The dispatch hook runs before gateway auth, so gate here. Fail closed."""
    if platform == "dots":
        return user_id == "owner"
    env = {"telegram": "TELEGRAM_ALLOWED_USERS", "slack": "SLACK_ALLOWED_USERS"}.get(platform)
    if not env:
        return False
    allowed = {u.strip() for u in os.environ.get(env, "").split(",") if u.strip()}
    return bool(allowed) and user_id in allowed


def _new_id(records: list) -> str:
    taken = {r.get("id") for r in records}
    while True:
        candidate = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(8))
        if candidate not in taken:
            return candidate


def _cap(records: list, platform_group: str) -> list:
    """Keep at most _CAP chat and _CAP api records; drop oldest inflight first."""
    def group(record):
        return "api" if record.get("platform") == "api_server" else "chat"
    mine = [r for r in records if group(r) == platform_group]
    while len(mine) > _CAP:
        victim = next((r for r in mine if r.get("state") == "inflight"), mine[0])
        records.remove(victim)
        mine.remove(victim)
    return records


def _transition_old_boot(records: list) -> list:
    """Old-boot started turns become interrupted; never-started ones are dropped."""
    kept = []
    for record in records:
        if record.get("boot") != _BOOT and record.get("state") in ("inflight", "resending"):
            if not record.get("session_id") and record.get("state") == "inflight":
                continue  # queued, never started: upstream replay owns it
            record["state"] = "interrupted"
            record["notified"] = False
        kept.append(record)
    return kept


def _notice_text(record: dict) -> str:
    text = record.get("text", "")
    shown = text if len(text) <= 1000 else text[:1000] + "…"
    return ("A restart interrupted your last request. It was not run again.\n"
            f"Your request: {shown}")


def _tap_line(record: dict) -> str:
    if record.get("platform") == "slack":
        return f"Reply `resend {record['id']}` to run it once, or `discard {record['id']}` to drop it."
    tap = f"Tap /resend_{record['id']} or /discard_{record['id']}."
    if record.get("platform") != "dots":
        return tap
    # The dots card shows whatever precedes the tap text; a quoted offer in it must not win.
    shown = " ".join(record.get("text", "").split()).replace("Tap /", "tap /")
    return f"{shown[:300]} {tap}"


def _claim_notices(platforms=None) -> list:
    """Mark unnotified interrupted records notified (under lock); return copies to send."""
    with _LOCK:
        records = _transition_old_boot(_load())
        claimed = []
        for record in records:
            if (record.get("state") == "interrupted" and not record.get("notified")
                    and record.get("platform") in _CHAT_PLATFORMS
                    and (platforms is None or record.get("platform") in platforms)):
                record["notified"] = True
                claimed.append(dict(record))
        _save(records)
        return claimed


def _unmark(record_id: str) -> None:
    with _LOCK:
        records = _load()
        for record in records:
            if record.get("id") == record_id and record.get("state") == "interrupted":
                record["notified"] = False
        _save(records)


def _adapter_for(gateway, platform: str, source=None):
    adapters = getattr(gateway, "adapters", None) or {}
    for key, adapter in adapters.items():
        if str(getattr(key, "value", key)) == platform:
            return adapter
    if source is not None and str(getattr(getattr(source, "platform", None), "value", "")) == platform:
        try:
            return gateway._delivery_adapter_for(source)
        except Exception:  # noqa: BLE001
            return None
    return None


async def _send(adapter, record: dict, content: str) -> bool:
    if adapter is None:
        return False
    try:
        if record.get("thread_id"):
            try:
                result = await adapter.send(record["chat_id"], content, reply_to=record["thread_id"])
            except TypeError:
                result = await adapter.send(record["chat_id"], content)
        else:
            result = await adapter.send(record["chat_id"], content)
    except Exception as error:  # noqa: BLE001
        logger.warning("interrupted-resend notice failed: %s", type(error).__name__)
        return False
    return getattr(result, "success", True) is not False


async def _flush_notices(gateway, source=None) -> None:
    for record in _claim_notices():
        adapter = _adapter_for(gateway, record["platform"], source)
        ok = await _send(adapter, record, _notice_text(record))
        if ok:
            # Separate send: on Dots the single tap line cardifies into buttons.
            ok = await _send(adapter, record, _tap_line(record))
        if not ok:
            _unmark(record["id"])


def _direct_send(record: dict) -> bool:
    """Boot-time telegram/slack notice via Bot API (no gateway handle at register)."""
    text = _notice_text(record) + "\n" + _tap_line(record)
    try:
        if record["platform"] == "telegram":
            token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
            if not token:
                return False
            request = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=json.dumps({"chat_id": record["chat_id"], "text": text}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
        elif record["platform"] == "slack":
            token = os.environ.get("SLACK_BOT_TOKEN", "")
            if not token:
                return False
            payload = {"channel": record["chat_id"], "text": text}
            if record.get("thread_id"):
                payload["thread_ts"] = record["thread_id"]
            request = urllib.request.Request(
                "https://slack.com/api/chat.postMessage",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {token}"}, method="POST")
        else:
            return False
        with urllib.request.urlopen(request, timeout=15) as response:
            body = json.loads(response.read() or b"{}")
        return bool(body.get("ok", True))
    except Exception as error:  # noqa: BLE001
        logger.warning("interrupted-resend direct notice failed: %s", type(error).__name__)
        return False


def _boot_thread() -> None:
    time.sleep(float(os.environ.get("INTERRUPTED_RESEND_DELAY", "20")))
    for _attempt in range(3):
        claimed = _claim_notices(platforms=("telegram", "slack"))
        if not claimed:
            return
        pending = []
        for record in claimed:
            if not _direct_send(record):
                _unmark(record["id"])
                pending.append(record)
        if not pending:
            return
        time.sleep(30)


def _is_gateway_process(argv=None) -> bool:
    argv = sys.argv if argv is None else argv
    return "gateway" in argv


def _record(platform, chat_id, user_id, text, thread_id=None, session_id=None):
    with _LOCK:
        records = _load()
        if any(r.get("state") == "resending" and r.get("platform") == platform
               and str(r.get("chat_id")) == str(chat_id) and r.get("text") == text
               for r in records):
            return  # Dots tap re-dispatch of a claimed resend; already preserved
        records.append({
            "id": _new_id(records), "platform": platform, "chat_id": str(chat_id),
            "user_id": str(user_id), "text": text, "thread_id": thread_id,
            "session_id": session_id, "state": "inflight", "boot": _BOOT,
            "notified": False, "created_at": time.time(),
        })
        _save(_cap(records, "api" if platform == "api_server" else "chat"))


def _claim_command(action, record_id, platform, chat_id, user_id):
    """Returns (status, text): claimed/dropped/expired, under one lock."""
    with _LOCK:
        records = _load()
        record = next((r for r in records if r.get("id") == record_id), None)
        if (record is None or record.get("platform") != platform
                or str(record.get("chat_id")) != str(chat_id)
                or str(record.get("user_id")) != str(user_id)
                or record.get("state") != "interrupted"):
            return "expired", None
        if action == "discard":
            records.remove(record)
            _save(records)
            return "dropped", None
        record["state"] = "resending"
        record["boot"] = _BOOT
        record["created_at"] = time.time()  # a deploy waits for recent chats only
        record["session_id"] = None  # re-stamped by pre_llm_call for the resend turn
        _save(records)
        return "claimed", record.get("text", "")


async def _reply(gateway, source, platform, chat_id, text):
    adapter = _adapter_for(gateway, platform, source)
    if adapter is not None:
        try:
            await adapter.send(chat_id, text)
        except Exception as error:  # noqa: BLE001
            logger.warning("interrupted-resend reply failed: %s", type(error).__name__)


async def _on_pre_gateway_dispatch(event=None, gateway=None, **_kwargs):
    """Record, notice, resend/discard. Never raises into dispatch."""
    try:
        source = getattr(event, "source", None)
        platform = str(getattr(getattr(source, "platform", None), "value", "") or "")
        chat_id = str(getattr(source, "chat_id", "") or "")
        user_id = str(getattr(source, "user_id", "") or "")
        text = getattr(event, "text", None)
        if gateway is not None:
            await _flush_notices(gateway, source)
        if platform not in _CHAT_PLATFORMS or not isinstance(text, str) or not text.strip():
            return None
        match = (_SLACK_COMMAND_RE if platform == "slack" else _COMMAND_RE).match(text.strip())
        if match:
            if not _authorized(platform, user_id):
                return {"action": "skip", "reason": "interrupted-resend-unauthorized"}
            action, record_id = match.group(1), match.group(2)
            status, original = _claim_command(action, record_id, platform, chat_id, user_id)
            if status == "claimed":
                return {"action": "rewrite", "text": original}
            await _reply(gateway, source, platform, chat_id,
                         "Dropped. That request will not run." if status == "dropped" else _EXPIRED)
            return {"action": "skip", "reason": "interrupted-resend"}
        if text.lstrip().startswith("/"):
            return None  # slash commands are not preserved requests
        if _authorized(platform, user_id):
            _record(platform, chat_id, user_id, text,
                    thread_id=getattr(source, "thread_id", None))
        return None
    except Exception as error:  # noqa: BLE001 - fail open
        logger.warning("interrupted-resend hook error: %s", type(error).__name__)
        return None


def _on_pre_llm_call(**kwargs):
    """Stamp session_id on the started turn's record; create api_server markers."""
    try:
        platform = str(kwargs.get("platform") or "")
        session_id = kwargs.get("session_id")
        user_message = kwargs.get("user_message")
        if not session_id or not isinstance(user_message, str):
            return None
        if platform == "api_server":
            _record(platform, session_id, kwargs.get("sender_id") or "", user_message,
                    session_id=session_id)
            return None
        with _LOCK:
            records = _load()
            sender_id = str(kwargs.get("sender_id") or "")
            matches = [r for r in records
                       if r.get("platform") == platform and r.get("text") == user_message
                       and (not sender_id or str(r.get("user_id")) == sender_id)
                       and (r.get("state") == "resending"
                            or (r.get("state") == "inflight" and not r.get("session_id")))]
            if len(matches) == 1:
                matches[0]["session_id"] = session_id
                _save(records)
    except Exception as error:  # noqa: BLE001
        logger.warning("interrupted-resend pre_llm error: %s", type(error).__name__)
    return None


def _clear_session(session_id):
    if not session_id:
        return
    with _LOCK:
        records = _load()
        kept = [r for r in records if r.get("session_id") != session_id]
        if len(kept) != len(records):
            _save(kept)


def _on_post_llm_call(**kwargs):
    try:
        _clear_session(kwargs.get("session_id"))
    except Exception as error:  # noqa: BLE001
        logger.warning("interrupted-resend post_llm error: %s", type(error).__name__)
    return None


def _on_session_end(**kwargs):
    try:
        if kwargs.get("interrupted"):
            return None  # the preserved request; a restart must not delete it
        if kwargs.get("completed") or kwargs.get("failed"):
            _clear_session(kwargs.get("session_id"))
    except Exception as error:  # noqa: BLE001
        logger.warning("interrupted-resend session_end error: %s", type(error).__name__)
    return None


def register(ctx):
    ctx.register_hook("pre_gateway_dispatch", _on_pre_gateway_dispatch)
    ctx.register_hook("pre_llm_call", _on_pre_llm_call)
    ctx.register_hook("post_llm_call", _on_post_llm_call)
    ctx.register_hook("on_session_end", _on_session_end)
    if _is_gateway_process():
        with _LOCK:
            _save(_transition_old_boot(_load()))
        threading.Thread(target=_boot_thread, daemon=True,
                         name="interrupted-resend-boot").start()
