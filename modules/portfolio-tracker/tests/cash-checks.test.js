import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadCashChecks, saveCashChecks } from "../src/cash-checks.js";
import { createTools, formatSyncResult } from "../src/mcp-server.js";
import { ToolRegistry } from "../src/tools.js";

const check = (date, broker, recorded) => ({ account_id: "a1", currency: "USD", date, broker, recorded });

describe("cash checks", () => {
    let dir, path;
    beforeEach(() => {
        dir = mkdtempSync(join(tmpdir(), "cash-"));
        path = join(dir, "data", "cash-checks.json");
    });
    afterEach(() => rmSync(dir, { recursive: true }));

    it("keeps the last matching day when a later check differs", () => {
        expect(loadCashChecks(path)).toEqual({});
        saveCashChecks(path, []);
        expect(loadCashChecks(path)).toEqual({});
        saveCashChecks(path, [check("2026-06-01", 100, 100.03)]);
        expect(loadCashChecks(path).a1).toMatchObject({ matches: true, matched_on: "2026-06-01" });
        saveCashChecks(path, [check("2026-06-02", 100, 101)]);
        expect(loadCashChecks(path).a1).toMatchObject({
            matches: false, date: "2026-06-02", matched_on: "2026-06-01",
        });
        saveCashChecks(path, [check("2026-05-30", 100, 100)]);
        expect(loadCashChecks(path).a1).toMatchObject({ date: "2026-06-02", matched_on: "2026-06-01" });
    });

    it("adds the saved check to its account in the status", async () => {
        saveCashChecks(path, [check("2026-06-01", 100, 100)]);
        const bridge = { getStatus: async () => ({ accounts: [{ account_id: "a1" }, { account_id: "a2" }] }) };
        const registry = new ToolRegistry({ cashChecksPath: path }, null, null, bridge);
        registry._computeStatusSgd = (raw) => raw;
        const { accounts } = await registry.executeTool("get_pp_status", {});
        expect(accounts[0].cash_check.matched_on).toBe("2026-06-01");
        expect(accounts[1].cash_check).toBeUndefined();
    });

    it("reports only a balance that differs", () => {
        const report = (c) => formatSyncResult({ sync_targets: [], flex_import: { cash_checks: [c], trades_imported: 1 } });
        expect(report(check("2026-06-01", 100, 100.03))).not.toMatch(/cash on/);
        expect(report(check("2026-06-01", 100, 101))).toMatch(/USD cash on 2026-06-01: IBKR has 100.00, Portfolio Performance has 101.00/);
    });
});

describe("portfolio_delete_cash_transaction", () => {
    const args = { transaction_id: "t1", expected_date: "2026-06-17", expected_amount: 0.03 };
    const run = async (deleteCashItem, pushed = "ok") => {
        const tools = {};
        const registry = {
            _ppBridge: {
                pull: vi.fn(async () => ({ status: "ok" })),
                push: vi.fn(async () => ({ status: pushed })),
                deleteCashItem: vi.fn(deleteCashItem),
            },
            _dedup: { removeByCorrelationId: vi.fn() },
        };
        createTools({ tool: (name, _d, _s, handler) => { tools[name] = handler; } }, registry);
        const out = await tools.portfolio_delete_cash_transaction(args);
        return { registry, out: JSON.parse(out.content[0].text) };
    };

    it("deletes, forgets the dedup entry and uploads", async () => {
        const { registry, out } = await run(async () => ({ status: "deleted" }));
        expect(registry._ppBridge.deleteCashItem).toHaveBeenCalledWith({
            transactionId: "t1", expectedDate: "2026-06-17", expectedAmount: 0.03,
        });
        expect(registry._dedup.removeByCorrelationId).toHaveBeenCalledWith("t1");
        expect(out.push.status).toBe("ok");
    });

    it("keeps the dedup entry when the upload fails", async () => {
        const { registry, out } = await run(async () => ({ status: "deleted" }), "error");
        expect(out.push.status).toBe("error");
        expect(registry._dedup.removeByCorrelationId).not.toHaveBeenCalled();
    });

    it("uploads nothing when the entry does not match", async () => {
        const { registry, out } = await run(async () => ({ status: "refused", reason: "the entry is dated 2026-06-16" }));
        expect(out.error).toBe("Delete failed");
        expect(registry._ppBridge.push).not.toHaveBeenCalled();
    });
});
