/**
 * The broker's own cash balance against the one recorded in Portfolio
 * Performance. The daily sync saves each comparison, and the net worth app reads
 * it: a balance that matches is a checked balance, even in a month with no entries.
 */
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

// ponytail: fixed allowance. IBKR keeps fractions of a cent and every recorded
// entry is rounded, so a few cents build up over the years. Make it grow with
// the entry count if this ever flags a correct account.
const ROUNDING = 0.05;

export const cashMatches = (check) => Math.abs(check.broker - check.recorded) < ROUNDING + 0.001;

export function loadCashChecks(path) {
    if (!path || !existsSync(path)) return {};
    try {
        return JSON.parse(readFileSync(path, "utf8"));
    } catch (e) {
        console.warn(`cash checks unreadable, starting again: ${e.message}`);
        return {};
    }
}

/** Save the latest comparison per account, and the last day on which it matched. */
export function saveCashChecks(path, checks) {
    if (!path || !checks?.length) return;
    const saved = loadCashChecks(path);
    for (const { account_id, currency, date, broker, recorded } of checks) {
        if (date < saved[account_id]?.date) continue; // an older statement imported again
        const matches = cashMatches({ broker, recorded });
        saved[account_id] = {
            currency, date, broker, recorded, matches,
            matched_on: matches ? date : saved[account_id]?.matched_on ?? null,
        };
    }
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(`${path}.tmp`, JSON.stringify(saved));
    renameSync(`${path}.tmp`, path);
}
