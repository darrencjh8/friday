/**
 * A payment that announces itself by email makes its Actual schedule surplus:
 * both book it. Find that schedule, so the owner can be asked to delete it.
 */
const DAY = 24 * 60 * 60 * 1000;
const NEAR_DAYS = 3;
// A bill can differ a little from what the schedule expects, but only when the
// payee is the same one.
const SAME_PAYEE_TOLERANCE = 0.15;

/** The due date and the one before it: posting moves `next_date` on at once. */
function occurrences(schedule) {
    const next = new Date(`${schedule.next_date}T00:00:00Z`);
    if (Number.isNaN(next.getTime())) return [];
    const { frequency, interval = 1 } = schedule.date || {};
    const months = { monthly: 1, yearly: 12 }[frequency];
    const days = { weekly: 7 }[frequency];
    const previous = new Date(next);
    if (months) {
        // Day 0 of the following month is the last day, so 31 March goes back
        // to 28 February and not to 3 March.
        previous.setUTCDate(1);
        previous.setUTCMonth(previous.getUTCMonth() - months * interval);
        const last = new Date(
            Date.UTC(previous.getUTCFullYear(), previous.getUTCMonth() + 1, 0),
        ).getUTCDate();
        previous.setUTCDate(Math.min(next.getUTCDate(), last));
    } else if (days) {
        previous.setUTCDate(previous.getUTCDate() - days * interval);
    } else {
        return [{ at: next, posted: false }];
    }
    return [
        { at: next, posted: false },
        { at: previous, posted: true },
    ];
}

/**
 * @returns {{id: string, name: string, next_date: string, posted: boolean}|null}
 *   `posted` is true when the schedule's turn for this payment has passed.
 */
export function findOverlappingSchedule(schedules, { amount_cents, date, payee_id }) {
    const amount = Number(amount_cents);
    const paid = Date.parse(`${date}T00:00:00Z`);
    if (!Array.isArray(schedules) || !(amount < 0) || !Number.isFinite(paid))
        return null;
    const matches = [];
    for (const s of schedules) {
        if (!s || s.completed || !s.posts_transaction) continue;
        const expected = Number(s.amount);
        if (!(expected < 0)) continue;
        const exact = expected === amount;
        const samePayee = Boolean(payee_id) && s.payee === payee_id;
        const close =
            Math.abs(expected - amount) <= Math.abs(expected) * SAME_PAYEE_TOLERANCE;
        if (!exact && !(samePayee && close)) continue;
        for (const { at, posted } of occurrences(s)) {
            const away = Math.abs(at.getTime() - paid) / DAY;
            if (away <= NEAR_DAYS)
                matches.push({ s, posted, rank: (samePayee ? 0 : 10) + away });
        }
    }
    matches.sort((a, b) => a.rank - b.rank);
    // Two different schedules that fit equally well: naming one is a guess.
    if (!matches.length || (matches[1] && matches[1].rank === matches[0].rank && matches[1].s.id !== matches[0].s.id))
        return null;
    const { s, posted } = matches[0];
    return { id: s.id, name: s.name || "unnamed", next_date: s.next_date, posted };
}
