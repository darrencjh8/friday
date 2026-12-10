/**
 * Load the daily Portfolio Performance balance-sync mapping from the private
 * wiki page. The page is mounted read-only into the container, so the cron run
 * reads the current mapping without a redeploy and without any account
 * identifier living in this repository.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

const REQUIRED = {
    emergency_primary: ["primary", "emergency_total"],
    emergency_secondary: ["secondary", "emergency_total"],
    warchest_primary: ["primary", "investment_total"],
    loans_primary: ["primary", "account_balances"],
};

function invalid() {
    throw new Error("Sync target mapping is invalid");
}

function validate(doc) {
    if (!doc || doc.version !== 1 || !Array.isArray(doc.targets)) {
        invalid();
    }
    const keys = new Set();
    const nonLoanDestinations = new Set();
    const targets = doc.targets.map((item) => {
        if (!item || typeof item.key !== "string" || !item.key || keys.has(item.key)) invalid();
        const expected = REQUIRED[item.key];
        if (!expected || item.budget !== expected[0] || item.metric !== expected[1]) invalid();
        if (
            typeof item.portfolio_account_id !== "string" ||
            !item.portfolio_account_id
        ) {
            invalid();
        }
        if (item.key !== "loans_primary") {
            if (nonLoanDestinations.has(item.portfolio_account_id)) invalid();
            nonLoanDestinations.add(item.portfolio_account_id);
        }
        keys.add(item.key);
        const target = {
            key: item.key,
            budget: item.budget,
            metric: item.metric,
            portfolio_account_id: item.portfolio_account_id,
        };
        // ponytail: actual_account_ids is ignored entirely (#482) — loan
        // accounts are classified by name at sync time, so old wiki JSON
        // with the key (any shape) and new JSON without it both validate.
        return target;
    });
    if (keys.size !== Object.keys(REQUIRED).length || Object.keys(REQUIRED).some((key) => !keys.has(key))) {
        invalid();
    }
    return targets;
}

export function loadSyncTargets(config = {}) {
    const file =
        config.syncTargetsFile ||
        (config.wikiDir ? join(config.wikiDir, "portfolio-sync-targets.md") : "");
    if (!file) throw new Error("Sync target mapping is not configured");

    let text;
    try {
        text = readFileSync(file, "utf8");
    } catch {
        throw new Error("Sync target mapping cannot be read");
    }

    const block = text.match(/```json[ \t]*\r?\n([\s\S]*?)\r?\n```/);
    let doc;
    try {
        doc = JSON.parse(block ? block[1] : "");
    } catch {
        invalid();
    }
    return validate(doc);
}
