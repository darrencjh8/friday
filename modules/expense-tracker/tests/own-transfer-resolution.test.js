import { describe, expect, it, vi } from "vitest";
import { AgentOrchestrator } from "../src/orchestrator.js";
import { mainAccountAtBank, parseBankMovement, resolveMovementAccounts } from "../src/bank-movement.js";
import { OWN_LEGAL_NAME_FACT, OWN_LEGAL_NAME_UPPER } from "./helpers/own-name.js";

const account = (id, name, extra = {}) => ({ id, name, closed: false, balance: 0, ...extra });
const ACCOUNTS = [
    account("ryt", "Ryt Bank", { balance: 500000 }),
    account("ryt-invest", "Ryt Invest"),
    account("card-a", "Affin Alpha Visa", { balance: -12345 }),
    account("card-b", "Affin Beta Visa", { balance: -6789 }),
];
const sent = (amount) =>
    `You've sent RM${amount} to ${OWN_LEGAL_NAME_UPPER} on 1/12/2026, 3:52 AM (GMT+8) using your Main Account.`;

async function run(body, { accounts = ACCOUNTS, rows = [] } = {}) {
    const calls = [];
    const payees = accounts.map((a) => ({ id: `p-${a.id}`, name: a.name, transfer_acct: a.id }));
    const tools = {
        executeTool: vi.fn(async (name, args) => {
            calls.push({ name, args });
            if (name === "fetch_context") return { accounts, categories: [], payees };
            if (name === "search_memory") return { results: [{ text: OWN_LEGAL_NAME_FACT, score: 1 }] };
            if (name === "list_facts") return { facts: [] };
            if (name === "fetch_recent_transactions") return rows;
            if (name === "check_duplicate" || name === "check_schedule_collision") return false;
            if (name === "find_link_candidate") return { candidate: null, matches: 0 };
            if (name === "find_inserted_transfer") return null;
            if (name === "reserve_transfer") return { status: "reserved", entry: { id: 1 } };
            if (name === "insert_transaction") return { id: "tx-1", account: args.account_id, amount: args.amount_cents, cleared: false };
            return true;
        }),
        getPhase1ToolSchemas: vi.fn(() => []),
        setEmailContext: vi.fn(),
    };
    const orch = new AgentOrchestrator({
        primaryCurrency: "SGD", secondaryCurrency: "MYR",
        primaryBudgetFile: "budget-sgd", secondaryBudgetFile: "budget-myr",
        llmProvider: "deepseek", llmApiKey: "test", deepseekApiKey: "test",
    }, tools);
    orch._llm.chat = vi.fn();
    const phase1 = await orch._runPhase1(body, { senderBank: "Ryt", receivedAt: "2026-11-30T19:52:00.000Z" });
    const out = phase1.action === "skip" ? phase1 : await orch._resolvePhase2(phase1);
    await orch._executePhase3(out);
    return {
        out,
        inserted: calls.filter((c) => c.name === "insert_transaction").map((c) => c.args),
        messages: calls.filter((c) => c.name === "notify_user").map((c) => c.args.message),
    };
}

describe("the account a bank's name alone means", () => {
    it("is the one called '<Bank> Bank' when others sit beside it", () => {
        expect(mainAccountAtBank("Ryt", ACCOUNTS)?.id).toBe("ryt");
    });

    it("stays unknown when no account, or only a closed one, carries the plain name", () => {
        expect(mainAccountAtBank("Ryt", [account("a", "Ryt Current"), account("b", "Ryt Invest")])).toBeNull();
        expect(mainAccountAtBank("Ryt", [
            account("a", "Ryt Bank", { closed: true }), account("b", "Ryt One"), account("c", "Ryt Two"),
        ])).toBeNull();
    });

    const source = (own) => resolveMovementAccounts(
        { direction: "outgoing", own_account: own, counterparty: null }, ACCOUNTS, [],
    ).source_account?.id;

    it("gives way to an account the alert names, and to digits nothing matches", () => {
        expect(source({ name: "Main Account", bank: "Ryt", suffix: null })).toBe("ryt");
        expect(source({ name: "Ryt Invest", bank: "Ryt", suffix: null })).toBe("ryt-invest");
        expect(source({ name: null, bank: "Ryt", suffix: "9999" })).toBeUndefined();
    });
});

describe("a transfer in the holder's own name", () => {
    it("goes to the one own account that owes exactly this amount", async () => {
        const { out, inserted, messages } = await run(sent("123.45"));
        expect(out._transfer).toMatchObject({ source_account_id: "ryt", destination_account_id: "card-a", amount_cents: 12345 });
        expect(inserted).toHaveLength(1);
        expect(messages).toEqual(["RM123.45 moved from Ryt Bank to Affin Alpha Visa on 2026-12-01, logged as a transfer"]);
    });

    it("stays Misc when no account, or more than one, owes that amount", async () => {
        const none = await run(sent("50.00"));
        expect(none.out).toMatchObject({ payee_name: "Misc", account_id: "ryt" });
        const two = ACCOUNTS.map((a) => (a.id === "card-b" ? { ...a, balance: -12345 } : a));
        expect((await run(sent("123.45"), { accounts: two })).out.payee_name).toBe("Misc");
    });

    const posted = {
        id: "s1", account: "ryt", amount: -90000, date: "2026-12-01",
        transfer_id: "s2", schedule: "sched-1", payee: "p-card-b",
    };

    it("is not booked again when its schedule already posted it, and says so", async () => {
        const { inserted, messages } = await run(sent("900.00"), { rows: [posted] });
        expect(inserted).toEqual([]);
        expect(messages).toEqual([
            "MYR 900 from Ryt Bank to Affin Beta Visa on 2026-12-01 was already in Actual from its schedule, so nothing was added.",
        ]);
    });

    const past = (id, date, extra) => ({ ...posted, id, date, schedule: null, payee: "p-card-a", category: "loan", ...extra });

    it("goes where that amount always went, with the category it had", async () => {
        const rows = [past("h1", "2026-10-01"), past("h2", "2026-11-01")];
        const { out, inserted } = await run(sent("900.00"), { rows });
        expect(out._transfer).toMatchObject({ source_account_id: "ryt", destination_account_id: "card-a" });
        expect(inserted).toEqual([expect.objectContaining({ amount_cents: -90000, payee_id: "p-card-a", category_id: "loan" })]);
    });

    it("stays Misc when that amount went to different accounts, or another account owes it", async () => {
        const mixed = [past("h1", "2026-10-01"), past("h2", "2026-11-01", { payee: "p-card-b" })];
        expect((await run(sent("900.00"), { rows: mixed })).out.payee_name).toBe("Misc");
        const owes = ACCOUNTS.map((a) => (a.id === "card-b" ? { ...a, balance: -90000 } : a));
        expect((await run(sent("900.00"), { rows: [past("h1", "2026-11-01")], accounts: owes })).out.payee_name).toBe("Misc");
    });

    it("is booked when the equal row is not a schedule's transfer near that day", async () => {
        for (const other of [{ schedule: null }, { transfer_id: null }, { date: "2026-11-20" }, { amount: 90000 }]) {
            const { inserted } = await run(sent("900.00"), { rows: [{ ...posted, ...other }] });
            expect(inserted).toHaveLength(1);
        }
    });
});

describe("an OCBC deposit with an empty reference", () => {
    it("does not take the footer as its reference", () => {
        const m = parseBankMovement(
            "A deposit was made in your account. Time of deposit: 12:41 AM Amount: SGD 4.00 Account that money was deposited in: (-333001) Reference: For assistance at any time, please call us at 1800-363 3333.",
            { senderBank: "OCBC", receivedAt: "2026-12-30T16:41:06.000Z" },
        );
        expect(m.reference_number).toBe("");
    });
});

describe("a held transfer whose account is unknown", () => {
    it("tells the amount and the reason", async () => {
        const messages = [];
        const orch = new AgentOrchestrator({ primaryCurrency: "SGD", secondaryCurrency: "MYR", llmProvider: "deepseek", llmApiKey: "test", deepseekApiKey: "test" }, {
            executeTool: vi.fn(async (name, args) => { if (name === "notify_user") messages.push(args.message); return true; }),
            getPhase1ToolSchemas: vi.fn(() => []),
            setEmailContext: vi.fn(),
        });
        orch._runPhase1 = async () => ({
            action: "insert", merchant: "JANE TAN", amount_cents: -3000, currency: "MYR", account_id: "",
            _hold_unresolved_transfer: true, _hold_cause: "source_account_ambiguous",
        });
        await orch.processEmail("uid-1", "From: a@example.com\r\nSubject: Transfer\r\n\r\nYour transfer", null, "a@example.com", "Transfer");
        expect(messages).toHaveLength(1);
        expect(messages[0]).toMatch(/^Held: MYR 30 transfer to "JANE TAN" was not booked/);
    });
});
