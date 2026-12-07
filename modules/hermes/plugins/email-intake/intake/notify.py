"""Owner messages for live email intake (issue #783, cutover PR 2).

One message per email, queued in the intake journal and delivered once:
the tracker's own words for a new booking or a statement (mail already booked
or skipped is silent), its learning offer, a review request with /replay
commands for uncertain mail, a blocked notice for a password-protected
statement, a notify rule's message, and a failure notice once retries are
spent. Shadow mode queues nothing.

Learning offers (/remember_, /forget_) and review requests (/replay_) go to
Dots verbatim through the Hermes `learning-offer` webhook, where the adapter
shows an offer as an approval card and a review request as a choice card.
Every other message goes to Dots through the Hermes `notify` webhook, the
same signed route expense-tracker's notify_user uses. Telegram (the Bot API
sendMessage, plain text) is only the fallback when no Dots route is set.
"""

import hashlib
import hmac
import json
import logging
import re
import time
import urllib.error
import urllib.request

from . import redact

logger = logging.getLogger(__name__)

SENT, RETRY, REJECTED = "sent", "retry", "rejected"
REPLAY_ID_LENGTH = 10
TELEGRAM_LIMIT = 4000
COMMAND = re.compile(r"/(remember|forget|replay)_")
BULLET = re.compile(r"^\s*[•·*\-]\s+(\S.*)$", re.MULTILINE)


def replay_id(evidence_hash):
    return evidence_hash[:REPLAY_ID_LENGTH]


def _subject(subject):
    return redact.scrub(" ".join(str(subject or "").split()))[:120] or "(no subject)"


def offer_text(candidate):
    """The tracker's offer wording: key, the descriptor it came from, payee and category."""
    offer_id = str(candidate.get("id", "")).lower()
    descriptor = candidate.get("descriptor", "")
    example = candidate.get("example") or ""
    source = f" (from {example})" if example and example != descriptor else ""
    category = f', category {candidate["category"]}' if candidate.get("category") else ""
    return (f'Remember "{descriptor}"{source} as {candidate.get("payee", "")}{category}? '
            f"Tap /remember_{offer_id} or /forget_{offer_id}. Nothing is saved until you choose.")


def _gist(text):
    """What the email is about when it lists it, e.g. DBS's "Unit Trust/ETF: Redemption"."""
    items = [redact.scrub(" ".join(m.split()))[:80] for m in BULLET.findall(str(text or ""))[:3]]
    return f" ({'; '.join(items)})" if items else ""


def review_text(domain, subject, evidence_hash, text="", document=""):
    rid = replay_id(evidence_hash)
    looks = f" It looks like {document}." if document else ""
    return (f'Needs review: email from {domain or "an unknown sender"}, "{_subject(subject)}"{_gist(text)}.{looks} '
            f"Book it with /replay_{rid}_tx (transaction), /replay_{rid}_stmt (statement) "
            f"or /replay_{rid}_pf (portfolio), or ignore it.")


def blocked_text(domain, subject):
    return (f'Couldn\'t open the password-protected statement from {domain or "an unknown sender"} '
            f'("{_subject(subject)}"). It stays unread.')


# Mail already booked earlier, or not a booking at all, needs nothing from the
# owner, so it sends no message. A new booking is always confirmed.
QUIET_STATUSES = ("duplicate", "skipped")


def result_text(records, domain, subject):
    """One message for an email whose legs all ended; None when there is nothing to say."""
    lines, failures = [], []
    for record in records:
        if record.get("_status") in QUIET_STATUSES:
            continue
        lines.extend(str(m) for m in (record.get("messages") or []) if str(m).strip())
        if record.get("_status") in ("failed", "invalid"):
            failures.append(record.get("reason") or record.get("action") or "error")
    if failures:
        lines.append(f'Could not process an email from {domain or "an unknown sender"} '
                     f'("{_subject(subject)}"): {", ".join(failures)}. It stays unread.')
    text = "\n".join(lines).strip()
    return text[:TELEGRAM_LIMIT] or None


def offers_text(records):
    """The learning offers, sent apart from the result so they reach Dots as approval cards."""
    offers = [offer_text(r["mapping_candidate"]) for r in records if r.get("mapping_candidate")]
    return "\n".join(offers)[:TELEGRAM_LIMIT] or None


class TelegramSender:
    def __init__(self, token, chat_id, post):
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = str(chat_id)
        self._post = post

    def __call__(self, text):
        """SENT; REJECTED when Telegram refuses this message for good; RETRY otherwise."""
        try:
            response = self._post(self._url, {"chat_id": self._chat_id, "text": text}, {})
        except urllib.error.HTTPError as error:
            if error.code in (400, 403):
                return REJECTED
            logger.warning("email-intake telegram send failed: HTTP %s", error.code)
            return RETRY
        except Exception as error:  # noqa: BLE001 - retried on the next flush
            logger.warning("email-intake telegram send failed: %s", type(error).__name__)
            return RETRY
        return SENT if isinstance(response, dict) and response.get("ok") else RETRY


def post_bytes(url, data, headers, timeout=30):
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


class WebhookSender:
    """Posts {"message": text} to the Hermes notify webhook, which delivers it to Dots."""

    def __init__(self, url, secret, post=post_bytes):
        self._url = url
        self._secret = secret
        self._post = post

    def __call__(self, text, request_id=None):
        """SENT; REJECTED when the webhook refuses this message for good; RETRY otherwise.

        A retry can follow a post that did arrive (a timeout after delivery), so the
        message's journal key goes out as X-Request-ID: the gateway drops a repeat of
        the same id within its idempotency window (one hour, in memory)."""
        data = json.dumps({"message": text}).encode()
        # The gateway rejects body-only HMAC (V1) as replayable: sign "<timestamp>.<body>" (V2)
        # with the timestamp header. V1 stays alongside for older receivers; V2 wins when present.
        timestamp = str(int(time.time()))
        headers = {
            "X-Webhook-Signature": hmac.new(self._secret.encode(), data, hashlib.sha256).hexdigest(),
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature-V2": hmac.new(self._secret.encode(), timestamp.encode() + b"." + data,
                                               hashlib.sha256).hexdigest(),
        }
        if request_id is not None:
            headers["X-Request-ID"] = f"email-intake:{request_id}"
        try:
            self._post(self._url, data, headers)
        except urllib.error.HTTPError as error:
            if error.code in (400, 413):
                return REJECTED
            # 401/404 are configuration faults: keep the message until they are fixed.
            logger.warning("email-intake notify webhook failed: HTTP %s", error.code)
            return RETRY
        except Exception as error:  # noqa: BLE001 - retried on the next flush
            logger.warning("email-intake notify webhook failed: %s", type(error).__name__)
            return RETRY
        return SENT


class Outbox:
    """Delivers queued messages in order; each is sent at most once.

    Messages with a tap command go to the `learning-offer` route when it is
    configured, the rest to Dots when it is configured, and anything without
    its route to Telegram. ponytail: one ordered queue for all, so an outage on any
    holds the others back until the next run; split the queue per channel if
    that ever bites.
    """

    def __init__(self, journal, send, dots=None, offers=None):
        self._journal = journal
        self._send = send
        self._dots = dots
        self._offers = offers

    def flush(self):
        """An outage keeps every message for later, in order; a rejected message is dropped and logged."""
        sent = 0
        for key, text, _attempts in self._journal.unsent_notifications():
            route = self._offers if COMMAND.search(text) else self._dots
            outcome = self._send(text) if route is None else route(text, request_id=key)
            if outcome == SENT:
                self._journal.mark_notification_sent(key)
                sent += 1
            elif outcome == REJECTED:
                logger.warning("email-intake notification rejected; dropped")
                self._journal.reject_notification(key)
            else:
                self._journal.note_notification_attempt(key)
                break  # keep order: try the rest next run
        return sent
