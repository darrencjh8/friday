/**
 * "Remember this mapping?" offers, shown in Dots as an approval card (issue #723).
 *
 * The model relays notifications and reads email, so it must never hold the
 * call that turns an offer into a fact. This module only SENDS the offer, to
 * the Hermes `learning-offer` webhook, which delivers it verbatim without the
 * model. Approve or Refuse on the card sends /remember_<id> or /forget_<id> as
 * the owner (typing the command on Telegram still works); a Hermes plugin that
 * runs before the model sees the message calls POST /learning/answer with an
 * HMAC the model cannot compute. Failures are logged, never thrown.
 */

import { createHmac, timingSafeEqual } from "crypto";
import { logger } from "./logging.js";

const ID_RE = /^[A-Z0-9]{1,16}$/;
const ACTIONS = ["remember", "forget"];

/** Derived, so the bot token itself never signs and no new secret exists. */
function commandKey(token) {
    return createHmac("sha256", token).update("learning-command").digest("hex");
}

/** Hex HMAC-SHA256 over `${action}:${ID}` (id upper-cased), keyed by commandKey. */
export function signAnswer(action, id, token) {
    return createHmac("sha256", commandKey(token)).update(`${action}:${String(id).toUpperCase()}`).digest("hex");
}

export function verifyAnswer(signature, action, id, token) {
    if (typeof signature !== "string" || !token) return false;
    const want = Buffer.from(signAnswer(action, id, token));
    const have = Buffer.from(signature);
    return want.length === have.length && timingSafeEqual(want, have);
}

/**
 * What an offer asks to remember: the key, the descriptor it was trimmed from,
 * the payee and, when Jev chose one, the category.
 */
export function offerSubject(offer) {
    const from = offer.example && offer.example !== offer.descriptor ? ` (from ${offer.example})` : "";
    const category = offer.category ? `, category ${offer.category}` : "";
    return `"${offer.descriptor}"${from} as ${offer.payee}${category}`;
}

/**
 * Hermes webhook signature headers. The gateway rejects body-only HMAC (V1) as replayable and
 * verifies V2: hex HMAC-SHA256 of "<timestamp>.<body>" with X-Webhook-Timestamp (epoch seconds).
 * V1 is kept alongside for older receivers; the gateway uses V2 when both are present.
 */
export function webhookSignatureHeaders(secret, body, now = Date.now()) {
    const timestamp = String(Math.floor(now / 1000));
    return {
        "X-Webhook-Signature": createHmac("sha256", secret).update(body).digest("hex"),
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature-V2": createHmac("sha256", secret).update(`${timestamp}.${body}`).digest("hex"),
    };
}

/** The offer as Dots turns into a Remember/Forget card. */
export function offerMessage(offer) {
    const runnerUp = offer.runnerUp ? ` (runner-up: ${offer.runnerUp})` : "";
    const id = offer.id.toLowerCase();
    return `Remember ${offerSubject(offer)}?${runnerUp} Tap /remember_${id} or /forget_${id}. Nothing is saved until you choose.`;
}

export class LearningNotifier {
    /** `url` is the learning-offer webhook; `secret` signs the body like notify_user does. */
    constructor({ url, secret, fetchFn = fetch }) {
        this._url = url;
        this._secret = secret;
        this._fetch = fetchFn;
    }

    async sendOffer({ offer }) {
        const body = JSON.stringify({ message: offerMessage(offer) });
        const response = await this._fetch(this._url, {
            method: "POST",
            headers: { "Content-Type": "application/json", ...webhookSignatureHeaders(this._secret, body) },
            body,
        });
        if (!response.ok) throw new Error(`learning-offer webhook failed: HTTP ${response.status}`);
    }
}

/** Express handler for POST /learning/answer. Never throws. */
export function createAnswerHandler({ registry, token, chatId }) {
    return async (req, res) => {
        const { id: rawId, action } = req.body || {};
        const id = typeof rawId === "string" ? rawId.toUpperCase() : "";
        const signature = req.get?.("X-Learning-Signature");
        if (
            !token ||
            !chatId ||
            !ACTIONS.includes(action) ||
            !ID_RE.test(id) ||
            !verifyAnswer(signature, action, id, token)
        ) {
            logger.warn({ event: "learning_answer_rejected" });
            return res.status(403).json({ ok: false, reason: "forbidden" });
        }
        try {
            const offer = registry._pendingLearning.get(id);
            if (!offer) return res.status(404).json({ ok: false, reason: "expired" });
            const { descriptor, payee } = offer;
            const extra = offer.category ? { category: offer.category } : {};
            if (action === "forget") {
                await registry._handle_decline_learning({ id });
                return res.json({ ok: true, result: "forgotten", descriptor, payee, ...extra });
            }
            const confirmed = await registry._confirmLearning(id);
            if (!confirmed.confirmed) return res.status(500).json({ ok: false, reason: "not_saved" });
            return res.json({ ok: true, result: "remembered", descriptor, payee, ...extra });
        } catch (error) {
            logger.warn({ event: "learning_answer_failed", error: error.message });
            return res.status(500).json({ ok: false, reason: "error" });
        }
    };
}

/**
 * Express handler for POST /notification/answer: the owner's tap on a wallet
 * notification card, signed by the learning-commands plugin like the answers
 * above, over the card id and the choice.
 */
export function createNotificationAnswerHandler({ service, token }) {
    return async (req, res) => {
        const { id, choice } = req.body || {};
        if (
            !/^[a-z0-9]{8}$/.test(String(id)) ||
            !Number.isInteger(choice) ||
            !verifyAnswer(req.get?.("X-Learning-Signature"), `wallet-${choice}`, id, token)
        ) {
            logger.warn({ event: "notification_answer_rejected" });
            return res.status(403).json({ status: "invalid", reason: "forbidden" });
        }
        return res.json(await service.answerNotification(id, choice));
    };
}
