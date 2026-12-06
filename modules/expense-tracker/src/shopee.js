/**
 * Shopee "payment has been confirmed" emails.
 *
 * Parsing and wiki route lookup only. Which account a payment method books to
 * (or whether it is skipped) is wiki data, read as facts; nothing here names an
 * account. Payee and category are resolved by the usual Phase 2 route.
 *
 * The email is read from its body, never from the sender: a forwarded copy
 * comes from the forwarder.
 */

const MONTHS = {
    jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6,
    jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12,
};

/** Labels that end a value when the HTML has been flattened to one line. */
const LABELS = [
    "Order ID", "Order Date", "Seller", "Variation", "Quantity", "Price",
    "Merchandise Subtotal", "Shopee Voucher", "Shop Voucher", "Shipping Fee",
    "Total Payment", "DELIVERY DETAILS", "PAYMENT DETAILS", "Payment Method",
    "Payment Date", "Amount Paid", "Recipient Name", "WHAT'S NEXT",
];
const NEXT_LABEL = `(?=\\s(?:${LABELS.map((l) => l.replace(/[.*+?^${}()|[\]\\']/g, "\\$&")).join("|")})\\b|\\s\\d+\\.\\s|$)`;

const PAYMENT_CONFIRMED_RE = /payment\b[^.]{0,60}\bhas been confirmed/i;

/** One line of text with table pipes and runs of whitespace collapsed. */
function flatten(text) {
    return String(text || "").replace(/[|\r\n\t ]+/g, " ").replace(/\s{2,}/g, " ").trim();
}

function field(flat, label) {
    const re = new RegExp(`${label}\\s*:\\s*(.+?)${NEXT_LABEL}`, "i");
    return flat.match(re)?.[1]?.trim() || "";
}

/** A Shopee order email carries an Order ID field and names Shopee. */
export function isShopeeOrderEmail(text) {
    const flat = flatten(text);
    return /shopee/i.test(flat) && /Order ID\s*:\s*[\[\s]*#?\w+/i.test(flat);
}

/**
 * True for the payment confirmation only. Shipped, delivered, refund and
 * cancelled emails carry amounts too and must never reach the booking path.
 */
export function isShopeePaymentConfirmation(text) {
    const flat = flatten(text);
    return (
        isShopeeOrderEmail(flat) &&
        PAYMENT_CONFIRMED_RE.test(flat) &&
        /Payment Method\s*:/i.test(flat) &&
        /Amount Paid\s*:/i.test(flat)
    );
}

/** "05 Dec 2026 16:43:51" -> "2026-12-05"; "" when it does not parse. */
function isoDate(text) {
    const iso = String(text || "").match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
    if (iso) return `${iso[1]}-${iso[2]}-${iso[3]}`;
    const dmy = String(text || "").match(/\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b/);
    if (dmy) return `${dmy[3]}-${dmy[2].padStart(2, "0")}-${dmy[1].padStart(2, "0")}`;
    const m = String(text || "").match(/(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})/);
    const month = m && MONTHS[m[2].toLowerCase()];
    if (!month) return "";
    return `${m[3]}-${String(month).padStart(2, "0")}-${String(Number(m[1])).padStart(2, "0")}`;
}

/**
 * Fields of a payment confirmation, or null when the text is not one.
 * `amount_cents` is null when the amount or its currency does not parse, so the
 * caller notifies instead of booking a guess.
 */
export function parseShopeePayment(text) {
    const whole = flatten(text);
    if (!isShopeePaymentConfirmation(whole)) return null;
    // The recipient's name, phone and address sit between these two headings;
    // nothing parsed below may ever read them.
    const flat = whole.replace(/DELIVERY DETAILS.*?(?=PAYMENT DETAILS|$)/gi, " ").replace(/\s{2,}/g, " ");

    const orderIds = [...flat.matchAll(/Order ID\s*:\s*[\[\s]*#?([A-Za-z0-9]+)/gi)].map((m) => m[1]);
    const sellers = [
        ...flat.matchAll(/Seller\s*:\s*[\[\s]*([^\]\[]+?)(?=\s*\]|\s\d+\.\s|\s(?:Order ID|Variation|Quantity|Price)\s*:|$)/gi),
    ].map((m) => m[1].trim());
    const items = [
        ...flat.matchAll(/\d+\.\s+(.+?)(?=\s(?:Variation|Quantity|Price|Merchandise Subtotal|Order ID|Seller)\s*:)/gi),
    ].map((m) => m[1].trim());
    const amountText = field(flat, "Amount Paid");
    const money = amountText.match(/^(S\$|SGD|RM|MYR|\$)\s*([\d,]+(?:\.\d{1,2})?)/i);
    const currency = money ? (/^(RM|MYR)$/i.test(money[1]) ? "MYR" : "SGD") : "";
    const value = money ? Number(money[2].replace(/,/g, "")) : NaN;
    const cents = Number.isFinite(value) ? Math.round(value * 100) : null;

    return {
        order_ids: [...new Set(orderIds)],
        sellers: [...new Set(sellers)],
        items,
        payment_method: field(flat, "Payment Method"),
        date: isoDate(field(flat, "Payment Date")) || isoDate(field(flat, "Order Date")),
        currency,
        amount_cents: cents,
    };
}

/**
 * What Jev reads: the shop and item lines only, rebuilt from parsed fields so
 * the recipient's name, phone and address never leave the process.
 */
export function shopeeEvidenceText(parsed) {
    return [
        `Shopee order ${parsed.order_ids.join(", ")}`,
        parsed.sellers.length ? `Seller: ${parsed.sellers.join(", ")}` : "",
        ...parsed.items.map((item, i) => `Item ${i + 1}: ${item}`),
    ].filter(Boolean).join("\n");
}

/** Case, spacing and punctuation folded, so wiki keys are matched forgivingly. */
function normalise(name) {
    return String(name || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

const BOOKS_RE = /^Payment method "(.+)" books to account (.+)$/i;
const SKIP_RE = /^Payment method "(.+)" is skipped$/i;

/**
 * The wiki route for a payment method, read from the full fact list. Every
 * token of a wiki key must appear in the method, and the longest key wins, so a
 * short key cannot capture a longer method that has its own row.
 *
 * @returns {{action: "skip"}|{action: "book", account: string}|null}
 */
export function routeForPaymentMethod(facts, method) {
    const tokens = new Set(normalise(method).split(" ").filter(Boolean));
    let best = null;
    for (const fact of facts || []) {
        const text = String(fact || "").trim();
        const skip = text.match(SKIP_RE);
        const book = skip ? null : text.match(BOOKS_RE);
        const keyText = skip?.[1] || book?.[1];
        if (!keyText) continue;
        const key = normalise(keyText).split(" ").filter(Boolean);
        if (!key.length || !key.every((t) => tokens.has(t))) continue;
        if (best && best.size >= key.length) continue;
        best = { size: key.length, route: skip ? { action: "skip" } : { action: "book", account: book[2].trim() } };
    }
    return best?.route || null;
}
