/**
 * Statements reconciled from chat must leave their end date in the journal:
 * the net worth app counts an account's age from period_end.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { Config } from "../src/config.js";
import { createTools, toolShapes } from "../src/mcp-server.js";
import {
    StatementJournal,
    ToolRegistry,
} from "../src/tools.js";

const STATEMENT = {
    account_id: "acc-1",
    period_start: "2026-10-29",
    period_end: "2026-11-28",
    matched_count: 3,
    outlier_count: 0,
    budget_id: "sgd",
};

let journal;
let registry;

beforeEach(() => {
    const env = { ACTUAL_PRIMARY_BUDGET_FILE: "sgd" };
    registry = new ToolRegistry(new Config(env));
    journal = new StatementJournal(":memory:");
    registry.setStatementJournal(journal);
});
afterEach(() => journal.close());

describe("record_statement over MCP", () => {
    it("is registered and writes the period to the journal", async () => {
        const tool = vi.fn();
        createTools({ tool }, registry);
        const call = tool.mock.calls.find((c) => c[0] === "record_statement");
        expect(call).toBeDefined();
        await call[3](STATEMENT);
        expect(journal.getHistory("acc-1")).toMatchObject([{ period_end: "2026-11-28" }]);
    });

    it("answers with the first record when the period is recorded again", async () => {
        const first = await registry.executeTool("record_statement", STATEMENT);
        const again = await registry.executeTool("record_statement", STATEMENT);
        expect(again).toEqual({ id: first.id, status: "already_recorded" });
        expect(journal.getHistory("acc-1")).toHaveLength(1);
    });

    it("accepts only real calendar dates", () => {
        const shape = z.object(toolShapes.record_statement);
        expect(shape.safeParse(STATEMENT).success).toBe(true);
        for (const period_end of ["Nov 2026", "2026-11-31", "28/11/2026"]) {
            expect(shape.safeParse({ ...STATEMENT, period_end }).success).toBe(false);
        }
    });
});

describe("reconcile_transaction", () => {
    beforeEach(() => {
        registry._get = vi.fn(async () => ({ notes: "" }));
        registry._post = vi.fn(async () => ({ status: "cleared" }));
    });

    it("asks for the statement period only when a statement was given", async () => {
        const args = { ab_transaction_ids: ["t1"], budget_id: "sgd" };
        const withRef = await registry.executeTool("reconcile_transaction", { ...args, statement_ref: "Nov 2026" });
        expect(withRef.next).toContain("record_statement");
        const without = await registry.executeTool("reconcile_transaction", args);
        expect(without).not.toHaveProperty("next");
    });
});
