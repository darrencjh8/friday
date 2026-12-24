/**
 * Taxonomy export to Google Sheets: PP-CLI's "Without Classification" residual
 * (unassigned holdings) has no sheet cell and is not an error (#81). The export
 * reads its own taxonomy, SHEET_EXPORT_TAXONOMY, not TAXONOMY_NAMES.
 * The approval step is tested here too, because CI gates on this file: no tap, no write.
 */
import { afterEach, beforeEach, describe, it, expect, vi } from "vitest";
import { signLoanAnswer } from "../src/loan-accounts.js";
import { SheetApproval, createSheetAnswerHandler, groupCells, summarize } from "../src/sheet-approval.js";
import { mkdtempSync, rmSync } from "node:fs";
import { Config } from "../src/config.js";
import { ToolRegistry, SHEET_EXPORT_TAXONOMY } from "../src/tools.js";
import { DedupJournal } from "../src/dedup.js";
import { MemoryStore } from "../src/memory.js";
import { tmpdir } from "os";
import { join } from "path";
import crypto from "crypto";

const REQUIRED_ENV = {
    DEEPSEEK_API_KEY: "sk-test",
    ACTUAL_BUDGET_URL: "http://test:5006",
    ACTUAL_BUDGET_PASSWORD: "pw",
    ACTUAL_PRIMARY_BUDGET_FILE: "test-budget",
    PP_XML_PATH: "/data/portfolio.xml",
    PP_JAR_PATH: "/app/pp-cli.jar",
    ONEDRIVE_CLIENT_ID: "test-client-id",
};

function registryWith(values, taxonomies = [{ name: SHEET_EXPORT_TAXONOMY, values }]) {
    const cfg = new Config(REQUIRED_ENV);
    cfg.googleSheetId = "sheet";
    cfg.googleServiceAccountJson = "{}";
    cfg.taxonomyNames = ["Regions (Liquid)"];
    cfg.taxonomySheetMapping = { Equity: "C2" };
    const dedup = new DedupJournal(join(tmpdir(), `test-taxexport-${crypto.randomUUID()}.db`));
    const registry = new ToolRegistry(cfg, new MemoryStore(":memory:"), dedup);
    registry.__ppBridge = {
        queryTaxonomies: vi.fn().mockResolvedValue({ taxonomies }),
    };
    registry._fetchLiveRates = vi.fn().mockResolvedValue({});
    const request = vi.fn().mockImplementation(async (cells) => ({ awaiting: cells.map((c) => c.cell), previous: null }));
    registry.sheetApproval = () => ({ request });
    registry.request = request;
    return registry;
}

// Building a ToolRegistry takes seconds on a loaded host; the default 5 s timeout flakes.
describe("ToolRegistry — _exportTaxonomiesToSheet", () => {
    it("skips the Without Classification residual instead of failing the export", async () => {
        const registry = registryWith([
            { value: "Equity", currency: "SGD", valuation_native: 100 },
            { value: "Without Classification", currency: "SGD", valuation_native: 5 },
        ]);

        const result = await registry._exportTaxonomiesToSheet();

        expect(result).toEqual({ status: "awaiting_approval", awaiting: ["C2"], previous: null, errors: [] });
        expect(registry.request).toHaveBeenCalledTimes(1);
        expect(registry.request).toHaveBeenCalledWith([{ label: "Equity", cell: "C2", value: 100 }], []);
    }, 30000);

    it("still reports a real classification with no cell", async () => {
        const registry = registryWith([
            { value: "Bonds", currency: "SGD", valuation_native: 7 },
        ]);

        const result = await registry._exportTaxonomiesToSheet();

        expect(result.status).toBe("partial");
        expect(JSON.stringify(result)).toContain("No cell mapping for 'Bonds'");
    }, 30000);

    it("reads Regions (Allocation), not the TAXONOMY_NAMES taxonomy", async () => {
        const registry = registryWith([
            { value: "Equity", currency: "SGD", valuation_native: 100 },
        ]);

        await registry._exportTaxonomiesToSheet();

        expect(SHEET_EXPORT_TAXONOMY).toBe("Regions (Allocation)");
        expect(registry._ppBridge.queryTaxonomies).toHaveBeenCalledTimes(1);
        expect(registry._ppBridge.queryTaxonomies).toHaveBeenCalledWith(["Regions (Allocation)"]);
    }, 30000);

    it("still exports when TAXONOMY_NAMES is unset", async () => {
        const registry = registryWith([
            { value: "Equity", currency: "SGD", valuation_native: 100 },
        ]);
        registry._config.taxonomyNames = [];

        const result = await registry._exportTaxonomiesToSheet();

        expect(result.status).toBe("awaiting_approval");
        expect(registry.request).toHaveBeenCalledWith([{ label: "Equity", cell: "C2", value: 100 }], []);
    }, 30000);

    it("fails the leg, writing nothing, when the PP file lacks the taxonomy", async () => {
        const registry = registryWith([], []);

        const result = await registry._exportTaxonomiesToSheet();

        expect(result).toEqual({
            status: "error",
            detail: "Taxonomy 'Regions (Allocation)' not found in the PP file",
        });
        expect(registry.request).not.toHaveBeenCalled();
    }, 30000);

    it("reports and logs a failed approval request instead of a completed export", async () => {
        const registry = registryWith([{ value: "Equity", currency: "SGD", valuation_native: 100 }]);
        registry.request.mockRejectedValue(new Error("sheets update_values failed (HTTP 400): denied"));
        const logged = vi.spyOn(console, "error").mockImplementation(() => {});

        const result = await registry._exportTaxonomiesToSheet();

        expect(result.status).toBe("partial");
        expect(result.errors).toEqual(["C2: sheets update_values failed (HTTP 400): denied"]);
        expect(logged).toHaveBeenCalledWith(expect.stringContaining("HTTP 400"));
        logged.mockRestore();
    }, 30000);

    it("does not ask to approve a figure that misses an exchange rate", async () => {
        const registry = registryWith([
            { value: "Equity", currencies: { SGD: 100, USD: 50 } },
        ]);

        const result = await registry._exportTaxonomiesToSheet();

        expect(result.errors).toEqual(["No exchange rate for USD (classification: Equity)"]);
        expect(registry.request).not.toHaveBeenCalled();
    }, 30000);

    it("tells the card which figures are missing", async () => {
        const registry = registryWith([
            { value: "Equity", currency: "SGD", valuation_native: 100 },
            { value: "gold", currencies: { USD: 50 } },
            { value: "Bonds", currency: "SGD", valuation_native: 7 },
        ]);
        registry._config.taxonomySheetMapping = { Equity: "C2", gold: "C3", crypto: "C4" };

        await registry._exportTaxonomiesToSheet();

        expect(registry.request).toHaveBeenCalledWith(
            [{ label: "Equity", cell: "C2", value: 100 }], ["gold", "crypto", "Bonds"]);
    }, 30000);
});

const CELLS = [
    { cell: "G3", value: 30.5, label: "B" },
    { cell: "B4", value: 40, label: "C/D" },
    { cell: "G2", value: 20, label: "A" },
];

describe("the approval step", () => {
let dir, sheet, client, cards, approval;
beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "sheet-approval-"));
    sheet = { "G2:G3": [1, 2], B4: [3] };
    cards = [];
    client = {
        readColumn: vi.fn(async (range) => sheet[range]),
        requestWrite: vi.fn(async (range) => ({ question: "Allow this? Tap /buy_1 or /skip_1.", state: `state ${range}` })),
        confirmWrite: vi.fn(async (range, values) => { sheet[range] = values.flat(); }),
    };
    approval = new SheetApproval({
        client, path: join(dir, "approval.json"), offerUrl: "http://hermes.test/learning-offer", secret: "s",
        fetchImpl: async (_url, { body }) => { cards.push(JSON.parse(body).message); return { ok: true }; },
    });
    vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => { rmSync(dir, { recursive: true, force: true }); vi.restoreAllMocks(); });
const cardId = (n = 0) => /\/sheet_([a-z0-9]+) or/.exec(cards[n])[1].toUpperCase();

describe("groupCells", () => {
    it("joins neighbours in a column, so five cells need two questions", () => {
        const cells = ["G2", "G3", "G4", "G5", "B4"].map((cell) => ({ cell }));
        expect(groupCells(cells).map((g) => g.range)).toEqual(["B4", "G2:G5"]);
    });
    it("keeps a gap, another tab and row 10 apart, and refuses anything but single cells", () => {
        expect(groupCells(["A9", "A10", "A12", "T!A11"].map((cell) => ({ cell }))).map((g) => g.range))
            .toEqual(["A9:A10", "A12", "T!A11"]);
        expect(() => groupCells([{ cell: "A1:B2" }])).toThrow("not a single cell");
        expect(() => groupCells([{ cell: "A1" }, { cell: "A1" }])).toThrow("mapped twice");
    });
});

describe("summarize", () => {
    const verdict = (a, b, cash) => summarize([
        { label: "A", old: a[0], value: a[1] }, { label: "B", old: b[0], value: b[1] },
        { label: "My cash", old: cash[0], value: cash[1] }])[0];
    it("is normal just below both limits", () => {
        expect(verdict([600, 650], [400, 432], [100, 109.9])).toBe("Looks normal");
    });
    it("names each figure that moved 10% or a share that moved one point", () => {
        expect(verdict([600, 528], [400, 400], [100, 110]))
            .toBe("Check this: A down 12.0%, B share up 3.1 points, Cash up 10.0%");
    });
    it("never calls a missing, blank or zero old value normal", () => {
        expect(verdict([undefined, 600], [400, 400], [100, 100])).toBe("Check this: no number in the sheet for A");
        expect(verdict([600, 600], [400, 400], [undefined, 100])).toBe("Check this: no number in the sheet for Cash");
        expect(verdict([600, 600], [400, 400], [0, 100])).toBe("Check this: Cash was 0");
    });
});

describe("SheetApproval", () => {
    it("shows one card with every figure and writes nothing", async () => {
        const result = await approval.request(CELLS);
        expect(result).toEqual({ awaiting: ["B4", "G2", "G3"], previous: null });
        expect(cards).toHaveLength(1);
        expect(cards[0]).toContain("\nWrites B4 40.00, G2 20.00, G3 30.50. Tap /sheet_");
        expect(cards[0]).toMatch(/^Check this: .*Google asks something new/);
        expect(cards[0]).toContain("\nGoogle asks: Allow this?");
        expect(cards[0].match(/\/\w+/g)).toHaveLength(2); // Google's text cannot add a command
        expect(client.confirmWrite).not.toHaveBeenCalled();
    });

    const usual = (range) => `You are about to update values in the spreadsheet **"x"**.\n\n` +
        `**Range:** \`'t'!${range}\` Allow this app to use update_values for this file?`;
    const askAsUsual = () => client.requestWrite.mockImplementation(async (range) => ({ question: usual(range), state: "s" }));

    it("shows a normal day in a few short lines, counting unchanged cells too", async () => {
        askAsUsual();
        Object.assign(sheet, { "G2:G3": [600, 400], B4: [50] });
        await approval.request([
            { cell: "G2", value: 606, label: "A" }, { cell: "G3", value: 400, label: "B" }, { cell: "B4", value: 50, label: "My cash" }]);
        expect(cards[0].replace(/ Tap .*/, "")).toBe(
            "Looks normal\nA 60.0% → 60.2%\nB 40.0% → 39.8%\nCash 50 → 50 SGD\nWrites G2 606.00, G3 400.00.");
    });

    it("says to check when the sheet cannot be read, and still writes nothing", async () => {
        askAsUsual();
        client.readColumn.mockRejectedValue(new Error("HTTP 503"));
        expect((await approval.request(CELLS)).awaiting).toEqual(["B4", "G2", "G3"]);
        expect(cards[0]).toMatch(/^Check this: the current sheet values could not be read\n/);
        expect(cards[0]).toContain("A ? → 22.1%");
        expect(client.confirmWrite).not.toHaveBeenCalled();
    });

    it("says to check when a figure is missing or a question names another range", async () => {
        askAsUsual();
        Object.assign(sheet, { "G2:G3": [20, 30], B4: [40] });
        await approval.request(CELLS, ["gold"]);
        expect(cards[0]).toMatch(/^Check this: no new figure for gold\n/);
        client.requestWrite.mockResolvedValue({ question: usual("G2:G9"), state: "s" });
        await approval.request(CELLS);
        expect(cards[1]).toMatch(/^Check this: Google asks something new\n/);
        expect(cards[1]).toContain("G2:G9");
    });

    it("writes exactly the shown figures after one yes, once", async () => {
        await approval.request(CELLS);
        expect(await approval.answer(cardId(), true)).toMatchObject({ outcome: "written", cells: 3, errors: [] });
        expect(client.confirmWrite.mock.calls).toEqual([
            ["B4", [[40]], "state B4"],
            ["G2:G3", [[20], [30.5]], "state G2:G3"],
        ]);
        expect(await approval.answer(cardId(), true)).toBeNull();
        expect(client.confirmWrite).toHaveBeenCalledTimes(2);
        expect(await approval.request(CELLS)).toEqual({ awaiting: [], previous: null }); // nothing new to ask
    });

    it("writes nothing after a no, and the next run says so once", async () => {
        await approval.request(CELLS);
        expect(await approval.answer(cardId(), false)).toMatchObject({ outcome: "refused" });
        expect(client.confirmWrite).not.toHaveBeenCalled();
        expect((await approval.request(CELLS)).previous).toMatchObject({ outcome: "refused" });
    });

    it("replaces an unanswered card, whose id then does nothing", async () => {
        await approval.request(CELLS);
        expect((await approval.request(CELLS)).previous).toMatchObject({ outcome: "not answered" });
        expect(await approval.answer(cardId(0), true)).toBeNull();
        expect(client.confirmWrite).not.toHaveBeenCalled();
    });

    it("ignores a card older than Google's 7 days", async () => {
        await approval.request(CELLS);
        const now = Date.now();
        vi.spyOn(Date, "now").mockReturnValue(now + 7 * 24 * 3600 * 1000 + 1);
        expect(await approval.answer(cardId(), true)).toBeNull();
        expect(client.confirmWrite).not.toHaveBeenCalled();
    });

    it("names the cells that failed, logs the error and reports it in the next run", async () => {
        await approval.request(CELLS);
        client.confirmWrite.mockImplementation(async (range, values) => {
            if (range === "B4") throw new Error("HTTP 500");
            sheet[range] = values.flat();
        });
        const done = await approval.answer(cardId(), true);
        expect(done).toMatchObject({ outcome: "failed", errors: ["B4 not updated: HTTP 500"] });
        expect(console.error).toHaveBeenCalledWith(expect.stringContaining("B4 not updated: HTTP 500"));
        const next = await approval.request(CELLS);
        expect(next.awaiting).toEqual(["B4"]);
        expect(next.previous.errors).toEqual(["B4 not updated: HTTP 500"]);
    });

    it("trusts the sheet when the reply to a good write is lost", async () => {
        await approval.request(CELLS);
        client.confirmWrite.mockImplementation(async (range, values) => { sheet[range] = values.flat(); throw new Error("timeout"); });
        expect(await approval.answer(cardId(), true)).toMatchObject({ outcome: "written" });
    });

    it("fails when the card cannot be sent, and leaves nothing to approve", async () => {
        approval.fetchImpl = async (_url, { body }) => { cards.push(JSON.parse(body).message); return { ok: false }; };
        await expect(approval.request(CELLS)).rejects.toThrow("could not be sent");
        expect(await approval.answer(cardId(), true)).toBeNull();
    });
});

describe("ToolRegistry — sheet writes", () => {
    it("offers the agent no tool that writes to the sheet directly", async () => {
        const registry = registryWith([]);
        expect(registry.getToolSchemas().filter((t) => /sheet/i.test(t.function.name))).toEqual([]);
        expect(await registry.executeTool("update_google_sheet", { spreadsheet_id: "s", range: "A1", values: [["1"]] }))
            .toEqual({ error: "Unknown tool: update_google_sheet" });
    }, 30000);
});

describe("POST /sheet/answer", () => {
    const call = (body, signature) => new Promise((resolve) => {
        const res = { code: 200, status(c) { this.code = c; return this; }, json(o) { resolve([this.code, o]); } };
        createSheetAnswerHandler({ approval: () => approval, token: "test-token" })({ body, get: () => signature }, res);
    });

    it("accepts only the owner's signed answer", async () => {
        await approval.request(CELLS);
        const id = cardId();
        for (const signature of [undefined, "bad", signLoanAnswer("nosheet", id, "test-token"), signLoanAnswer("sheet", id, "other")]) {
            expect((await call({ id, action: "sheet" }, signature))[0]).toBe(403);
        }
        expect(client.confirmWrite).not.toHaveBeenCalled();
        const signature = signLoanAnswer("sheet", id, "test-token");
        expect(await call({ id, action: "sheet" }, signature)).toMatchObject([200, { ok: true, result: "sheet-written", cells: 3 }]);
        expect((await call({ id, action: "sheet" }, signature))[0]).toBe(404);
    });
});
});
