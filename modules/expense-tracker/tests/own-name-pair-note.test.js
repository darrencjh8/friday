import { describe, expect, it, vi } from "vitest";
import { AgentOrchestrator, ownNameNote } from "../src/orchestrator.js";

// An own-name debit booked as Misc that then links to the waiting credit must
// not tell the user the far account is unknown: Friday turned that into a
// question ("Which of your accounts was on the other side?") about a transfer
// that was already linked.
describe("own-name Misc notification after pairing", () => {
    const config = {
        primaryCurrency: "SGD", secondaryCurrency: "MYR",
        primaryBudgetFile: "budget-sgd", secondaryBudgetFile: "budget-myr",
        llmProvider: "deepseek", llmApiKey: "sk-test", deepseekApiKey: "sk-test",
    };

    it("still says the far account is unknown when nothing linked", () => {
        expect(ownNameNote({ _own_name_misc: true, amount_cents: -99692 })).toContain("couldn't tell");
    });

    it("names the linked account once the pair is joined", async () => {
        const tools = {
            executeTool: vi.fn(async (name, args) => {
                if (name === "find_link_candidate")
                    return args.account_id === "ocbc"
                        ? { candidate: { id: "credit-row", account_id: "ocbc" }, matches: 1 }
                        : { candidate: null, matches: 0 };
                if (name === "link_transfer_pair") return { status: "linked" };
                return true;
            }),
        };
        const orch = new AgentOrchestrator(config, tools);
        const llmOutput = {
            _own_name_misc: true,
            budget_id: "budget-sgd",
            date: "2026-12-02",
            amount_cents: -99692,
            _pair_other_accounts: ["ocbc", "dbs"],
            _pair_account_names: { ocbc: "OCBC 360", dbs: "DBS Account" },
            _pair_untagged: true,
        };
        expect(await orch._pairWaitingDebit({ llmOutput, creditRowId: "debit-row" })).toBe(true);
        const note = ownNameNote(llmOutput);
        expect(note).toBe(" as a transfer to OCBC 360, linked to the matching leg already booked there");
        expect(note).not.toContain("couldn't tell");
    });
});
