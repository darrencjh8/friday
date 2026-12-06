import { describe, it, expect, vi } from "vitest";
import { email } from "./helpers/shopee-email.js";

/**
 * A Shopee payment confirmation books by what the WIKI says about its payment
 * method: to a named account, or skipped. Nothing about a route is in code.
 * Payee and category come from the usual Phase 2 route. Synthetic data only.
 */

const ROUTES = [
    'Payment method "SPayLater" books to account Pay Later Demo',
    'Payment method "Mari Credit Card Instant Checkout" books to account Card Demo',
    'Payment method "Credit/Debit Card" is skipped',
];

const ACCOUNTS = {
    "primary-budget": [
        { id: "acc-paylater", name: "Pay Later Demo", closed: false },
        { id: "acc-card", name: "Card Demo", closed: false },
        { id: "acc-other", name: "Other Demo", closed: false },
    ],
    "secondary-budget": [
        { id: "acc-paylater-my", name: "Pay Later Demo", closed: false },
        { id: "acc-card-my", name: "Card Demo", closed: false },
    ],
};

function makeTools({ routes = ROUTES, seen = [], resolved = null, accounts = ACCOUNTS, bookedRefs = [] } = {}) {
    const calls = [];
    const tools = {
        calls,
        executeTool: vi.fn(async (name, args) => {
            calls.push({ name, args });
            if (name === "list_facts") return { facts: routes };
            if (name === "fetch_context") return { accounts: accounts[args.budget_id] || [], categories: [], payees: [] };
            if (name === "search_memory") return { results: [] };
            if (name === "check_order_ref") return args.refs.some((r) => bookedRefs.includes(r) || seen.includes(r));
            if (name === "resolve_merchant") return resolved;
            if (name === "insert_transaction") return { id: "txn-1" };
            if (name === "check_duplicate") return false;
            return true;
        }),
        getPhase1ToolSchemas: vi.fn(() => []),
        setEmailContext: vi.fn(),
    };
    return tools;
}

async function makeOrchestrator(tools) {
    const { AgentOrchestrator } = await import("../src/orchestrator.js");
    const orch = new AgentOrchestrator(
        {
            primaryCurrency: "SGD",
            secondaryCurrency: "MYR",
            primaryBudgetFile: "primary-budget",
            secondaryBudgetFile: "secondary-budget",
            llmProvider: "deepseek",
            llmApiKey: "test-key",
            deepseekApiKey: "test-key",
        },
        tools,
    );
    // The model must never be asked: the route is the wiki's.
    orch._llm = { chat: vi.fn() };
    return orch;
}

const names = (tools) => tools.calls.map((c) => c.name);
const call = (tools, name) => tools.calls.find((c) => c.name === name);
const run = (orch, body, uid = "uid-1") =>
    orch.processEmail(uid, body, null, "forwarder@example.test", "Fwd: Your payment has been confirmed");

describe("Shopee payment confirmation", () => {
    it("books a mapped pay-later method to the wiki's account, negative, with no model call", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email({ method: "SPayLater", amount: "S$26.40" }));

        expect(result.action).not.toBe("notified");
        const insert = call(tools, "insert_transaction");
        expect(insert.args.account_id).toBe("acc-paylater");
        expect(insert.args.amount_cents).toBe(-2640);
        expect(insert.args.budget_id).toBe("primary-budget");
        expect(insert.args.date).toBe("2026-12-05");
        expect(insert.args.notes).toContain("260000AAAAAAAA");
        expect(orch._llm.chat).not.toHaveBeenCalled();
        expect(names(tools)).toContain("mark_email_read");
        expect(call(tools, "record_order_ref").args.refs).toEqual(["260000AAAAAAAA"]);
    });

    it("books the Mari checkout to the card the wiki names", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        await run(orch, email({ method: "Mari Credit Card Instant Checkout", amount: "S$22.52" }));

        expect(call(tools, "insert_transaction").args.account_id).toBe("acc-card");
        expect(call(tools, "insert_transaction").args.amount_cents).toBe(-2252);
    });

    it("skips silently a method the wiki marks skipped", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email({ method: "Credit/Debit Card" }));

        expect(result.action).toBe("skipped");
        expect(names(tools)).toContain("mark_email_read");
        expect(names(tools)).not.toContain("insert_transaction");
        expect(names(tools)).not.toContain("notify_user");
    });

    it("holds, unread, a method with no wiki row", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email({ method: "ShopeePay" }));

        expect(result.action).toBe("notified");
        expect(call(tools, "notify_user").args.message).toContain("ShopeePay");
        expect(names(tools)).not.toContain("insert_transaction");
        expect(names(tools)).not.toContain("mark_email_read");
    });

    it("holds every payment when the wiki has no routes at all", async () => {
        const tools = makeTools({ routes: [] });
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email({ method: "SPayLater" }));

        expect(result.action).toBe("notified");
        expect(names(tools)).not.toContain("insert_transaction");
    });

    it("books a Malaysian email in the MYR budget", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        await run(orch, email({ method: "SPayLater", amount: "RM1,234.50" }));

        const insert = call(tools, "insert_transaction");
        expect(insert.args.budget_id).toBe("secondary-budget");
        expect(insert.args.account_id).toBe("acc-paylater-my");
        expect(insert.args.amount_cents).toBe(-123450);
    });

    it("recognises a re-forwarded order by its order ID and does not book it twice", async () => {
        const tools = makeTools({ bookedRefs: ["260000AAAAAAAA"] });
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email());

        expect(result.action).toBe("duplicate");
        expect(names(tools)).not.toContain("insert_transaction");
        expect(names(tools)).toContain("mark_email_read");
    });

    it("books two different orders of the same amount, never using the amount lookback", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        await run(orch, email({ orders: [["260000AAAAAAAA", "shopa", "Item A"]] }), "uid-1");
        await run(orch, email({ orders: [["260000BBBBBBBB", "shopb", "Item B"]] }), "uid-2");

        expect(tools.calls.filter((c) => c.name === "insert_transaction")).toHaveLength(2);
        expect(names(tools)).not.toContain("check_duplicate");
    });

    it("books a multi-order checkout once, with every order ID", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        await run(
            orch,
            email({ orders: [["260000AAAAAAAA", "shopa", "Item A"], ["260000BBBBBBBB", "shopb", "Item B"]] }),
        );

        expect(tools.calls.filter((c) => c.name === "insert_transaction")).toHaveLength(1);
        expect(call(tools, "record_order_ref").args.refs).toEqual(["260000AAAAAAAA", "260000BBBBBBBB"]);
    });

    it("does not record the order when the insert fails, so the retry can book it", async () => {
        const tools = makeTools();
        const base = tools.executeTool.getMockImplementation();
        tools.executeTool.mockImplementation(async (name, args) =>
            name === "insert_transaction" ? { error: "boom" } : base(name, args),
        );
        const orch = await makeOrchestrator(tools);

        await run(orch, email());

        expect(names(tools)).not.toContain("record_order_ref");
    });

    it("hands the usual payee route the merchant and the items, never the delivery details", async () => {
        const tools = makeTools({ resolved: { payee: "Household", source: "jev", confidence: 0.8 } });
        const orch = await makeOrchestrator(tools);

        await run(orch, email());

        const resolve = call(tools, "resolve_merchant");
        expect(resolve.args.merchant).toBe("Shopee");
        expect(resolve.args.evidence.text).toContain("Demo Ceramic Mug");
        expect(JSON.stringify(resolve.args)).not.toMatch(/Demo Person|6500000000|EXAMPLE ROAD/);
        // The payee is whatever the existing route returned, never one invented here.
        expect(call(tools, "insert_transaction").args.imported_description).toBe("Household");
    });

    it("books Misc when the usual route finds no payee", async () => {
        const tools = makeTools({ resolved: null });
        const orch = await makeOrchestrator(tools);

        await run(orch, email());

        expect(call(tools, "insert_transaction").args.imported_description).toBe("Misc");
    });

    it("holds when the wiki's account does not exist in the budget", async () => {
        const tools = makeTools({ accounts: { "primary-budget": [{ id: "x", name: "Unrelated Thing", closed: false }] } });
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email());

        expect(result.action).toBe("notified");
        expect(names(tools)).not.toContain("insert_transaction");
        expect(names(tools)).not.toContain("mark_email_read");
    });

    it("never books a delivered or refund Shopee email, even when the model would", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);
        orch._llm.chat.mockResolvedValue({
            choices: [{ message: { content: JSON.stringify({ merchant: "Shopee", amount_cents: -1234, date: "2026-12-05", currency: "SGD", account_id: "acc-paylater", account_name: "Pay Later Demo", skip: false }) } }],
        });

        const result = await run(orch, email({ confirmed: false }));

        expect(result.action).toBe("skipped");
        expect(names(tools)).not.toContain("insert_transaction");
        expect(orch._llm.chat).not.toHaveBeenCalled();
    });

    it("holds a payment with no readable date instead of booking it today", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email({ date: "sometime" }).replace(/Order Date:[^\n]*/g, ""));

        expect(result.action).toBe("notified");
        expect(names(tools)).not.toContain("insert_transaction");
    });

    it("still reports a booked order as booked when recording its order ID fails", async () => {
        const tools = makeTools();
        const base = tools.executeTool.getMockImplementation();
        tools.executeTool.mockImplementation(async (name, args) => {
            if (name === "record_order_ref") throw new Error("disk full");
            return base(name, args);
        });
        const orch = await makeOrchestrator(tools);

        const result = await run(orch, email());

        expect(result.action).not.toBe("error");
        expect(tools.calls.filter((c) => c.name === "insert_transaction")).toHaveLength(1);
    });

    it("caps an overlong payment method in the notification", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);

        await run(orch, email({ method: "X".repeat(500) }));

        expect(call(tools, "notify_user").args.message.length).toBeLessThan(300);
    });

    it("holds a zero or unsupported-currency amount instead of booking it", async () => {
        for (const amount of ["S$0.00", "Rp 50.000"]) {
            const tools = makeTools();
            const orch = await makeOrchestrator(tools);
            const result = await run(orch, email({ amount }));
            expect(result.action).toBe("notified");
            expect(names(tools)).not.toContain("insert_transaction");
        }
    });

    it("leaves a delivered email to the classifier, never the booking path", async () => {
        const tools = makeTools();
        const orch = await makeOrchestrator(tools);
        orch._llm.chat.mockResolvedValue({ choices: [{ message: { content: '{"skip":true,"reasoning":"not a payment"}' } }] });

        await run(orch, email({ confirmed: false }));

        expect(names(tools)).not.toContain("check_order_ref");
        expect(names(tools)).not.toContain("insert_transaction");
    });
});
