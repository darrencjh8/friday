/**
 * #33: card picks and transfer bookings stop offering accounts the owner
 * said are closed or are cancelling. One new structured fact shape
 * (`<Name> is closed`), enforced where accounts are served
 * (fetch_accounts / fetch_context) and where transfers are validated
 * (_validateTransferTarget). All account names are synthetic.
 *
 * Tests 1, 2, 3, 5 and 6 are RED at base; 4, 7 and 8 guard behaviour that
 * must not change.
 */
import { describe, it, expect } from "vitest";
import { tmpdir } from "os";
import { join } from "path";
import { unlinkSync } from "fs";
import { Config } from "../src/config.js";
import { ToolRegistry } from "../src/tools.js";
import { MemoryStore } from "../src/memory.js";

const testEnv = {
    DEEPSEEK_API_KEY: "sk-test",
    ACTUAL_BUDGET_URL: "http://test:5006",
    ACTUAL_BUDGET_PASSWORD: "pw",
    ACTUAL_PRIMARY_BUDGET_FILE: "test-budget",
    DEDUP_DB_PATH: ":memory:",
};

const BUDGET = "test-budget";

/** Stub `_get`/`_post`/`_patch` on the registry so no network is touched. */
function stubApi(registry, { accounts, payees = [], categories = [] } = {}) {
    registry._get = async (path) => {
        if (path.startsWith("/accounts/balance/")) return { balance: 0 };
        if (path === "/accounts") return accounts;
        if (path === "/payees") return payees;
        if (path === "/categories") return categories;
        return [];
    };
    registry._post = async (path, body) => ({ id: "inserted", ...body });
    registry._patch = async (path, fields) => ({
        id: path.split("/").pop(),
        ...fields,
    });
}

function registryWithFacts(facts) {
    const cfg = new Config(testEnv);
    const memory = { listFacts: () => facts };
    return new ToolRegistry(cfg, memory);
}

describe("remembered closed accounts (#33)", () => {
    it("33-closed-fact-excluded-from-fetch-accounts", async () => {
        const accounts = [
            { id: "a-alpha", name: "Alpha Card", closed: false },
            { id: "a-beta", name: "Beta Card", closed: false },
        ];
        const registry = registryWithFacts(["Alpha Card is closed"]);
        stubApi(registry, { accounts });

        const result = await registry.executeTool("fetch_accounts", {
            budget_id: BUDGET,
        });
        expect(result.map((a) => a.id)).toEqual(["a-beta"]);
    });

    it("33-closed-fact-excluded-from-fetch-context", async () => {
        const accounts = [
            { id: "a-alpha", name: "Alpha Card", closed: false },
            { id: "a-beta", name: "Beta Card", closed: false },
        ];
        const registry = registryWithFacts(["Alpha Card is closed"]);
        stubApi(registry, { accounts });

        const result = await registry.executeTool("fetch_context", {
            budget_id: BUDGET,
        });
        expect(result.accounts.map((a) => a.id)).toEqual(["a-beta"]);
    });

    it("33-transfer-to-remembered-closed-refused-with-alternatives", async () => {
        const accounts = [
            { id: "a-alpha", name: "Alpha Card", closed: false },
            { id: "a-beta", name: "Beta Card", closed: false },
            { id: "a-gamma", name: "Gamma Card", closed: false },
        ];
        const payees = [
            { id: "payee-beta", name: "Beta Card", transfer_acct: "a-beta" },
        ];
        const registry = registryWithFacts(["Beta Card is closed"]);
        stubApi(registry, { accounts, payees });

        const result = await registry.executeTool("insert_transaction", {
            budget_id: BUDGET,
            account_id: "a-alpha",
            payee_id: "payee-beta",
            date: "2026-11-30",
            amount_cents: -1000,
        });
        expect(result).toEqual({
            error: "Transfer destination Beta Card is closed. Open alternatives: Alpha Card, Gamma Card.",
        });
    });

    it("33-transfer-to-actual-closed-unchanged", async () => {
        const accounts = [
            { id: "a-alpha", name: "Alpha Card", closed: false },
            { id: "a-beta", name: "Beta Card", closed: true },
        ];
        const payees = [
            { id: "payee-beta", name: "Beta Card", transfer_acct: "a-beta" },
        ];
        const registry = registryWithFacts([]);
        stubApi(registry, { accounts, payees });

        const result = await registry.executeTool("insert_transaction", {
            budget_id: BUDGET,
            account_id: "a-alpha",
            payee_id: "payee-beta",
            date: "2026-11-30",
            amount_cents: -1000,
        });
        expect(result).toEqual({
            error: "Transfer destination is closed or unavailable.",
        });
    });

    it("33-closure-fact-structured-dedup", async () => {
        const memoryPath = join(tmpdir(), `memory-33-${Date.now()}.md`);
        const memory = new MemoryStore(memoryPath);
        const accounts = [{ id: "a-alpha", name: "Alpha Card", closed: false }];
        const registry = new ToolRegistry(new Config(testEnv), memory);
        stubApi(registry, { accounts });
        try {
            const first = await registry.executeTool("learn_fact", {
                fact: "Alpha Card is closed",
                budget_id: BUDGET,
            });
            expect(first.added).toBe(true);
            // Same entity + relation + value, different raw text: the
            // exact-text dedup (level 1) does not fire, so the structured
            // dedup (level 2) must.
            const second = await registry.executeTool("learn_fact", {
                fact: "Alpha  Card is closed",
                budget_id: BUDGET,
            });
            expect(second).toMatchObject({
                added: false,
                skipped: true,
                reason: "structured duplicate",
            });
        } finally {
            try {
                unlinkSync(memoryPath);
            } catch (_) {}
        }
    });

    it("33-closure-name-must-match-exactly", async () => {
        const accounts = [
            { id: "a-x-account", name: "X Account", closed: false },
            { id: "a-x-card", name: "X Card", closed: false },
        ];
        const registry = registryWithFacts(["X Account is closed"]);
        stubApi(registry, { accounts });

        const result = await registry.executeTool("fetch_accounts", {
            budget_id: BUDGET,
        });
        expect(result.map((a) => a.id)).toEqual(["a-x-card"]);
    });

    it("33-closure-bare-name-twin-keeps-live-card", async () => {
        // "X Account" is Actual-closed, "X Card" live; a bare-name fact
        // ("X is closed") is ambiguous against the full list, so it
        // excludes nothing and the live card stays served.
        const accounts = [
            { id: "a-x-account", name: "X Account", closed: true },
            { id: "a-x-card", name: "X Card", closed: false },
        ];
        const registry = registryWithFacts(["X is closed"]);
        stubApi(registry, { accounts });

        const result = await registry.executeTool("fetch_accounts", {
            budget_id: BUDGET,
        });
        expect(result.map((a) => a.id)).toEqual(["a-x-card"]);
    });

    it("33-no-memory-store-keeps-old-behavior", async () => {
        const accounts = [
            { id: "a-alpha", name: "Alpha Card", closed: false },
            { id: "a-beta", name: "Beta Card", closed: false },
        ];
        const registry = new ToolRegistry(new Config(testEnv));
        stubApi(registry, { accounts });

        const result = await registry.executeTool("fetch_accounts", {
            budget_id: BUDGET,
        });
        expect(result.map((a) => a.id)).toEqual(["a-alpha", "a-beta"]);
    });
});
