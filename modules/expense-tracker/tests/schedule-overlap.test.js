import { describe, expect, it, vi } from "vitest";
import { findOverlappingSchedule } from "../src/schedule-overlap.js";

const monthly = (over = {}) => ({
    id: "s1",
    name: "Broadband",
    amount: -2999,
    payee: "p1",
    next_date: "2026-12-16",
    posts_transaction: true,
    completed: false,
    date: { frequency: "monthly", interval: 1 },
    ...over,
});
const paid = (over = {}) => ({ amount_cents: -2999, date: "2026-12-15", payee_id: "p1", ...over });

describe("findOverlappingSchedule", () => {
    it("finds a schedule that is still to post", () => {
        expect(findOverlappingSchedule([monthly()], paid())).toMatchObject({ name: "Broadband", posted: false });
    });

    it("finds a schedule that has just posted and moved on to next month", () => {
        expect(findOverlappingSchedule([monthly({ next_date: "2027-01-16" })], paid())).toMatchObject({ posted: true });
    });

    it("goes back to the end of a shorter month", () => {
        const s = monthly({ next_date: "2027-03-31" });
        expect(findOverlappingSchedule([s], paid({ date: "2027-02-28" }))).toMatchObject({ posted: true });
    });

    it("accepts a slightly different amount only for the same payee", () => {
        expect(findOverlappingSchedule([monthly()], paid({ amount_cents: -2834 }))).not.toBeNull();
        expect(findOverlappingSchedule([monthly()], paid({ amount_cents: -2834, payee_id: "p2" }))).toBeNull();
    });

    it.each([
        ["money coming in", [monthly({ amount: 2999 })], paid({ amount_cents: 2999 })],
        ["a schedule that only reminds", [monthly({ posts_transaction: false })], paid()],
        ["a finished schedule", [monthly({ completed: true })], paid()],
        ["another time of the month", [monthly()], paid({ date: "2026-12-05" })],
        ["two schedules that fit equally", [monthly(), monthly({ id: "s2", name: "Other" })], paid()],
        ["an unreadable list", { error: "down" }, paid()],
    ])("leaves out %s", (_, schedules, payment) => {
        expect(findOverlappingSchedule(schedules, payment)).toBeNull();
    });
});

async function book({ schedules, duplicate = false, output = {} }) {
    const { AgentOrchestrator } = await import("../src/orchestrator.js");
    const calls = [];
    const orch = new AgentOrchestrator(
        { primaryCurrency: "SGD", secondaryCurrency: "MYR", primaryBudgetFile: "b", secondaryBudgetFile: "c", llmProvider: "deepseek", llmApiKey: "test", deepseekApiKey: "test" },
        {
            executeTool: vi.fn(async (name, args) => {
                calls.push({ name, args });
                if (name === "check_duplicate") return duplicate;
                if (name === "insert_transaction") return { id: "row" };
                if (name === "fetch_schedules") {
                    if (schedules instanceof Error) throw schedules;
                    return schedules;
                }
                return true;
            }),
            getPhase1ToolSchemas: vi.fn(() => []),
            setEmailContext: vi.fn(),
        },
    );
    const payment = {
        should_process: true, action: "insert", currency: "SGD", budget_id: "b", account_id: "card", account_name: "Card",
        payee_name: "Broadband Co", merchant: "Broadband Co", category_id: "c1", category_name: "Bills", ...paid(), ...output,
    };
    const run = () => orch._executePhase3({ ...payment });
    return { first: await run(), run, calls, told: () => calls.filter((c) => c.name === "notify_user").map((c) => c.args.message) };
}

describe("a payment that comes by email and is also scheduled", () => {
    it("books the email and asks the owner to delete the schedule", async () => {
        const { calls, told } = await book({ schedules: [monthly()] });
        expect(calls.some((c) => c.name === "insert_transaction")).toBe(true);
        expect(told()[0]).toMatch(/schedule "Broadband" will book it again on 2026-12-16.*please delete it in Actual/);
    });

    it("asks also when the schedule had booked it first", async () => {
        const { first, calls, told } = await book({ duplicate: true, schedules: [monthly({ next_date: "2027-01-16" })] });
        expect(first.action).toBe("duplicate");
        expect(calls.some((c) => c.name === "insert_transaction")).toBe(false);
        expect(told()).toHaveLength(1);
        expect(told()[0]).toMatch(/already in Actual.*please delete it/);
    });

    it("asks once per due date", async () => {
        const { run, told } = await book({ schedules: [monthly()] });
        await run();
        expect(told().filter((m) => /please delete/.test(m))).toHaveLength(1);
    });

    it("names no schedule for a duplicate without one, and books when the list cannot be read", async () => {
        expect((await book({ duplicate: true, schedules: [] })).told()).toEqual([expect.not.stringMatching(/schedule/)]);
        const { calls, told } = await book({ schedules: new Error("down") });
        expect(calls.some((c) => c.name === "insert_transaction")).toBe(true);
        expect(told()[0]).not.toMatch(/schedule/);
    });
});
