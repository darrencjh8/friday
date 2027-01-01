/**
 * Two payments of one amount on neighbouring days are ordinary. Each alert
 * must be booked, while the same payment typed by hand or posted by a schedule
 * must not be booked twice.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Config } from "../src/config.js";
import { AgentOrchestrator } from "../src/orchestrator.js";
import { ToolRegistry } from "../src/tools.js";

const PAYEES = ["Water", "Phone", "Family A", "Family B", "Misc"].map((name) => ({ id: name, name }));

describe("payments of the same amount", () => {
    let rows, told, tools, orch, down;

    beforeEach(() => {
        rows = [];
        told = [];
        down = false;
        vi.stubGlobal("fetch", vi.fn(async (url, init) => {
            const u = new URL(url);
            const answer = (body, ok = true) => ({ ok, status: ok ? 200 : 500, json: async () => body, text: async () => "" });
            if (u.pathname === "/transactions" && init?.method === "POST") {
                const b = JSON.parse(init.body);
                const row = { id: `row-${rows.length}`, account: b.account, date: b.date, amount: b.amount, payee: b.payee, notes: b.notes };
                rows.push(row);
                return answer({ id: row.id });
            }
            if (u.pathname === "/transactions") {
                if (down) return answer({ error: "down" }, false);
                const q = u.searchParams;
                return answer(rows.filter((r) => r.account === q.get("account_id") && r.date >= q.get("since_date") && r.date <= q.get("until_date")));
            }
            return answer(u.pathname === "/payees" ? PAYEES : []);
        }));
        const config = new Config({
            DEEPSEEK_API_KEY: "sk-test", ACTUAL_BUDGET_URL: "http://test:5006", ACTUAL_BUDGET_PASSWORD: "pw",
            ACTUAL_PRIMARY_BUDGET_FILE: "b", DEDUP_DB_PATH: ":memory:",
        });
        tools = new ToolRegistry(config);
        tools._handle_notify_user = async ({ message }) => told.push(message);
        tools._handle_mark_email_read = async () => true;
        tools._handle_learn_fact = async () => ({});
        orch = new AgentOrchestrator(config, tools);
    });
    afterEach(() => vi.unstubAllGlobals());

    const alert = async (payee, date, over = {}) =>
        (await orch._executePhase3({
            should_process: true, action: "insert", currency: "MYR", budget_id: "b", account_id: "bank", account_name: "Bank",
            payee_name: payee, payee_id: payee, merchant: payee, amount_cents: -1000, date, ...over,
        })).action;
    const typed = (over) => rows.push({ id: "typed", account: "bank", amount: -1000, payee: "Water", ...over });

    it("books the next day's payment to somebody else", async () => {
        expect(await alert("Water", "2026-11-30")).toBe("inserted");
        expect(await alert("Phone", "2026-12-01")).toBe("inserted");
        expect(rows).toHaveLength(2);
    });

    it("books the same payee again on the next day, as a daily fare", async () => {
        expect(await alert("Water", "2026-12-01")).toBe("inserted");
        expect(await alert("Water", "2026-12-02")).toBe("inserted");
    });

    it("books two people paid on one day", async () => {
        expect(await alert("Family A", "2026-12-01")).toBe("inserted");
        expect(await alert("Family B", "2026-12-01")).toBe("inserted");
    });

    it("does not book the same payment twice, and says so", async () => {
        await alert("Water", "2026-12-01");
        expect(await alert("Water", "2026-12-01")).toBe("duplicate");
        expect(rows).toHaveLength(1);
        expect(told.at(-1)).toMatch(/already in Actual, so it was not added. If it was a second payment/);
    });

    it.each([
        ["typed by hand a day off", { date: "2026-12-02" }],
        ["posted by its schedule three days off", { date: "2026-12-04", schedule: "s1" }],
    ])("leaves out a payment %s", async (_, row) => {
        typed(row);
        expect(await alert("Phone", "2026-12-01")).toBe("duplicate");
        expect(rows).toHaveLength(1);
    });

    it("still sees the typed row next to another alert's row", async () => {
        await alert("Water", "2026-12-01");
        typed({ date: "2026-12-02", payee: "Phone" });
        expect(await alert("Phone", "2026-12-02")).toBe("duplicate");
    });

    it("keeps an order's row for the bank's own alert", async () => {
        await alert("Water", "2026-12-01", { _order_refs: ["order-1"] });
        expect(await alert("Misc", "2026-12-02")).toBe("duplicate");
    });

    it("shows a statement line the rows themselves, not a verdict", async () => {
        typed({ date: "2026-11-30", notes: "Statement: Nov 2026", cleared: true });
        const check = () => tools.executeTool("check_statement_duplicate", { date: "2026-12-01", amount_cents: -1000, account_id: "bank", budget_id: "b" });
        expect(await check()).toEqual({ rows: [{ id: "typed", date: "2026-11-30", payee: "Water", notes: "Statement: Nov 2026", cleared: true }] });
        rows.length = 0;
        expect(await check()).toEqual({ rows: [] });
        down = true;
        expect((await check()).error).toMatch(/Do not insert/);
    });
});
