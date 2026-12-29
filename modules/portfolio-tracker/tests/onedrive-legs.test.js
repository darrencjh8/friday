/**
 * Regression tests for the Medium findings from dev-loop code review rounds 2 and 3.
 *
 * M1 — the IBKR flex legs are silent. The sync payload carries four remote legs
 * (pull, flex_pull, flex_import, push) but only pull and push were rendered, so an
 * expired IBKR token produced a log identical to a healthy run. Same defect class
 * as #627, one leg over.
 *
 * M2 — the Actual Budget early return drops the legs entirely. tools.js returns
 * { error, sync_targets } before the payload is assembled, so formatSyncResult got
 * no pull/push keys at all and rendered the empty string. A coincident AB outage
 * plus a dead OneDrive grant made the #627 fix invisible again.
 *
 * M3 — the flex_import branch keyed on status === "error", but the only producer
 * (PpClient.importIbkr) sets status:"ok" unconditionally and reports per-item
 * failures in a separate errors[] list. The branch was dead code, so an import
 * that dropped every trade rendered as a clean sync.
 *
 * M4 — the flex_pull branch reported "Not configured" (flex tokens unset, the
 * config.js default) as a failing leg on every run, which trains the operator to
 * ignore the very signal M1 exists to make visible.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { formatSyncResult } from "../src/mcp-server.js";
import { ToolRegistry } from "../src/tools.js";
import { pullFromOneDrive, pushToOneDrive } from "../src/onedrive.js";
import { PpJavaBridge } from "../src/java_bridge.js";

describe("M1 — IBKR flex legs are surfaced", () => {
    it("reports a failed flex_pull even when the OneDrive round trip is healthy", () => {
        // The exact shape _computeSyncAll() builds at tools.js:1064-1070 when
        // pullFlexXml() returns { success: false } and importIbkr is never called.
        const raw = {
            summary: "Synced 3/3 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: false, error: "IBKR Flex error 1012: Token has expired" },
            flex_import: null,
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "📊 2026-07-12\n\nLiquid SGD 100,000" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("IBKR flex: IBKR Flex error 1012: Token has expired");
        // The healthy OneDrive legs must not be reported as failures.
        expect(out).not.toContain("OneDrive pull");
        expect(out).not.toContain("OneDrive push");
        // The analysis body still renders.
        expect(out).toContain("Liquid SGD 100,000");
    });

    it("reports a failed flex_pull when there is no analysis", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: false, error: "Token has expired" },
            push: { status: "ok", detail: "uploaded" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("IBKR flex: Token has expired");
    });

    it("leaves a healthy flex leg out of the failure lines", () => {
        // A healthy run must stay byte-identical: flex_pull.success is true, so
        // nothing is prepended. The flex_import summary is already rendered by the
        // existing header, so a successful import adds no error line.
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: { trades_imported: 3, dividends_imported: 1 },
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "📊 2026-07-12\n\nLiquid SGD 100,000" },
        };
        expect(formatSyncResult(raw)).toBe("📊 2026-07-12\n\nLiquid SGD 100,000");
    });

    it("reports the real PpClient shape where every item failed to import", () => {
        // PpClient.importIbkr (PpClient.java) sets status:"ok" UNCONDITIONALLY and
        // puts per-item failures in errors[]. So the shape below is the only one a
        // dropped import can produce: the previous status === "error" branch was
        // dead code, and this rendered as a completely clean sync while every trade
        // and dividend for the period was dropped.
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: {
                status: "ok",
                trades_imported: 0,
                dividends_imported: 0,
                other_imported: 0,
                securities_created: 0,
                items_skipped: 0,
                errors: ["Failed to insert item: CONID mismatch"],
            },
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "📊 2026-07-12\n\nLiquid SGD 100,000" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("IBKR import:");
        expect(out).toContain("Failed to insert item: CONID mismatch");
    });

    it("still reports a status:'error' flex_import", () => {
        // Kept as a defensive case: if the producer ever does set an error status,
        // that leg must not be reported as clean.
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: { status: "error", detail: "import threw" },
            push: { status: "ok", detail: "uploaded" },
        };
        expect(formatSyncResult(raw)).toContain("IBKR import: import threw");
    });

    it("leaves a clean flex_import with an empty errors list out of the failure lines", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: {
                status: "ok",
                trades_imported: 2,
                dividends_imported: 0,
                other_imported: 0,
                errors: [],
            },
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "BODY" },
        };
        expect(formatSyncResult(raw)).not.toContain("IBKR import:");
    });
});

describe("M1 — a total silent drop is reported, a partial skip is not", () => {
    // PpClient.importIbkr counts an item as skipped at four sites that never touch
    // errors[] (PpClient.java): an unmapped account, a null portfolio, a null
    // account key, or an unhandled item type. So a statement where everything was
    // skipped carries errors:[] and used to render byte-identical to a healthy run.
    const skipped = (items_skipped, imported = {}) => ({
        status: "ok",
        trades_imported: 0,
        dividends_imported: 0,
        other_imported: 0,
        securities_created: 0,
        items_skipped,
        errors: [],
        ...imported,
    });

    it("flags a statement where nothing was imported and everything was skipped", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: skipped(37),
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "BODY" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("IBKR import: nothing imported");
        expect(out).toContain("37 items skipped");
    });

    it("uses the singular for a single skipped item", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            flex_import: skipped(1),
        };
        expect(formatSyncResult(raw)).toContain("all 1 item skipped");
    });

    it("leaves a partial skip alongside a real import as a success", () => {
        // Skipping some items next to a genuine import is normal: duplicates and
        // already-held positions. Flagging that would be a false alarm.
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: skipped(5, { trades_imported: 2 }),
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "BODY" },
        };
        expect(formatSyncResult(raw)).not.toContain("IBKR import:");
    });

    it("leaves an empty statement alone", () => {
        // Nothing imported and nothing skipped is an empty statement, not a drop.
        const raw = {
            summary: "Synced 1/1 accounts",
            flex_import: skipped(0),
        };
        expect(formatSyncResult(raw)).not.toContain("IBKR import:");
    });

    it("prefers the errors[] line over the skipped line when both apply", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            flex_import: { ...skipped(4), errors: ["Failed to insert item: CONID"] },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("1 item failed to import");
        expect(out).not.toContain("nothing imported");
    });
});

describe("M3/M4 — a skipped or unconfigured flex integration is not a failure", () => {
    it("does not report the not-configured sentinel as a failing flex_pull", () => {
        // config.js defaults both flex tokens to "", so "not configured" is the
        // steady state of a deployment that does not use IBKR flex. Reporting it
        // on every run put a warning on every healthy sync, which trains the
        // operator to ignore the line M1 exists to make visible.
        const raw = {
            summary: "HEALTHY",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: false, skipped: true, error: "Not configured" },
            flex_import: null,
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "BODY" },
        };
        expect(formatSyncResult(raw)).toBe("BODY");
    });

    it("still reports a real flex_pull failure", () => {
        // The other side of the boundary: a genuine remote failure keeps its line.
        const raw = {
            summary: "HEALTHY",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: false, error: "IBKR Flex error 1012: Token has expired" },
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "BODY" },
        };
        expect(formatSyncResult(raw)).toContain("IBKR flex: IBKR Flex error 1012");
    });
});

// The guard above is only trustworthy if the producer actually emits `skipped`.
// Without this, deleting that line from pullFlexXml leaves every other test green
// while an unconfigured deployment starts logging a failing leg again.
describe("M4 — pullFlexXml marks the not-configured case as skipped", () => {
    const saved = {};
    afterEach(() => {
        for (const k of ["IBKR_FLEX_TOKEN", "IBKR_FLEX_QUERY_ID"]) {
            if (saved[k] === undefined) delete process.env[k];
            else process.env[k] = saved[k];
        }
    });

    it("returns skipped:true, not a plain failure, when the tokens are unset", async () => {
        saved.IBKR_FLEX_TOKEN = process.env.IBKR_FLEX_TOKEN;
        saved.IBKR_FLEX_QUERY_ID = process.env.IBKR_FLEX_QUERY_ID;
        delete process.env.IBKR_FLEX_TOKEN;
        delete process.env.IBKR_FLEX_QUERY_ID;

        const { pullFlexXml, NOT_CONFIGURED_ERROR } = await import("../src/ibkr_flex.js");
        const res = await pullFlexXml();
        expect(res.success).toBe(false);
        expect(res.skipped).toBe(true);
        expect(res.error).toBe(NOT_CONFIGURED_ERROR);

        // And the renderer stays quiet on exactly what the producer returned.
        const out = formatSyncResult({
            summary: "HEALTHY",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: res,
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "BODY" },
        });
        expect(out).toBe("BODY");
    });

    it("does not mark a configured integration as skipped", async () => {
        saved.IBKR_FLEX_TOKEN = process.env.IBKR_FLEX_TOKEN;
        saved.IBKR_FLEX_QUERY_ID = process.env.IBKR_FLEX_QUERY_ID;
        process.env.IBKR_FLEX_TOKEN = "tkn";
        process.env.IBKR_FLEX_QUERY_ID = "qid";
        const { pullFlexXml } = await import("../src/ibkr_flex.js");
        // fetch is stubbed to fail, so this exercises the real failure path rather
        // than the configuration path; the point is only that `skipped` is absent.
        const origFetch = globalThis.fetch;
        globalThis.fetch = async () => {
            throw new Error("network down");
        };
        try {
            const res = await pullFlexXml();
            expect(res.success).toBe(false);
            expect(res.skipped).toBeUndefined();
        } finally {
            globalThis.fetch = origFetch;
        }
    });
});

describe("L7 — an other_imported-only success is still reported", () => {
    it("prints the IBKR line for corporate actions with no trades or dividends", () => {
        // PpClient emits other_imported for corporate actions. A statement
        // carrying only those imported fine, but the header only looked at trades
        // and dividends, so the sync summary claimed nothing was imported.
        // No `analysis` key: on the analysis path the renderer returns the analysis
        // body, which carries its own header, so the IBKR line belongs to the
        // no-analysis surface this pins.
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            flex_pull: { success: true },
            flex_import: {
                status: "ok",
                trades_imported: 0,
                dividends_imported: 0,
                other_imported: 4,
                errors: [],
            },
            push: { status: "ok", detail: "uploaded" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("IBKR: 4 other");
        expect(out).not.toContain("0 trades");
        expect(out).not.toContain("0 dividends");
    });

    it("still prints a trades-and-dividends success", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            flex_import: {
                status: "ok",
                trades_imported: 3,
                dividends_imported: 1,
                other_imported: 0,
                errors: [],
            },
        };
        expect(formatSyncResult(raw)).toContain("IBKR: 3 trades, 1 dividends");
    });

    it("prints nothing for an import that brought nothing in", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            flex_import: {
                status: "ok",
                trades_imported: 0,
                dividends_imported: 0,
                other_imported: 0,
                errors: [],
            },
        };
        expect(formatSyncResult(raw)).not.toContain("IBKR:");
    });
});

describe("M2 — the AB early return cannot suppress the OneDrive signal", () => {
    it("renders the dead-grant lines when the sync aborted on the AB budget fetch", () => {
        // The real shape from tools.js:954 — reached when fetchBudget() throws, so
        // the payload is never assembled and pull/push are absent entirely.
        const raw = {
            error: "Budget SGD Budget: HTTP 500: boom",
            sync_targets: [
                { name: "Warchest", status: "skipped", delta: 0, error: "OneDrive not synced" },
            ],
        };
        const out = formatSyncResult(raw);
        // The empty string was the defect: the operator saw nothing at all.
        expect(out).not.toBe("");
        // The aborting error itself must be visible, or the cause is lost.
        expect(out).toContain("Budget SGD Budget: HTTP 500: boom");
    });

    it("still reports the OneDrive legs when the payload carries them alongside the abort", () => {
        // Once the early return carries the leg results (the fix in tools.js), a
        // coincident AB outage and a dead grant must both be visible.
        const raw = {
            error: "Budget SGD Budget: HTTP 500: boom",
            sync_targets: [],
            pull: { status: "error", detail: "Token HTTP 400" },
            push: { status: "error", detail: "Token HTTP 400" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("⚠️ OneDrive pull: Token HTTP 400");
        expect(out).toContain("⚠️ OneDrive push: Token HTTP 400");
        expect(out).toContain("Budget SGD Budget: HTTP 500: boom");
    });

    it("renders nothing but the abort for a bare { error } with no other detail", () => {
        // The degenerate case the fix must not over-render: no analysis, no legs,
        // no targets. Previously "".
        const out = formatSyncResult({ error: "boom" });
        expect(out).toContain("boom");
    });
});

describe("M2 — the real _computeSyncAll early return carries the legs", () => {
    // The renderer tests above hand-build the payload, so they would still pass if
    // tools.js went back to returning { error, sync_targets }. This drives the real
    // method so the early return itself is covered.

    function makeRegistry(bridge, syncTargetsFile) {
        const cfg = {
            ppXmlPath: "/tmp/does-not-exist.xml",
            ppJarPath: "/tmp/pp-cli.jar",
            ppPassword: "",
            taxonomyNames: ["Regions (Liquid)"],
            ...(syncTargetsFile ? { syncTargetsFile } : {}),
        };
        const memory = {
            load: () => ({}),
            save: () => {},
            _facts: [],
        };
        const dedup = { check: () => false, record: () => {}, bulkSeed: () => 0 };
        return new ToolRegistry(cfg, dedup, memory, bridge);
    }

    it("reports every target and the leg results when the budget fetch fails", async () => {
        const bridge = {
            pull: vi.fn().mockResolvedValue({
                status: "ok",
                detail: "downloaded",
            }),
            push: vi.fn().mockResolvedValue({ status: "ok", detail: "uploaded" }),
            updateBalance: vi.fn().mockResolvedValue({ status: "updated" }),
            getStatus: vi.fn().mockResolvedValue({ summary: {} }),
            queryTaxonomies: vi.fn().mockResolvedValue({ taxonomies: [] }),
        };
        const dir = mkdtempSync(join(tmpdir(), "sync-targets-"));
        const file = join(dir, "portfolio-sync-targets.md");
        writeFileSync(
            file,
            "```json\n" +
                JSON.stringify({
                    version: 1,
                    targets: [
                        { key: "emergency_primary", budget: "primary", metric: "emergency_total", portfolio_account_id: "pp-emergency" },
                        { key: "emergency_secondary", budget: "secondary", metric: "emergency_total", portfolio_account_id: "pp-secondary" },
                        { key: "warchest_primary", budget: "primary", metric: "investment_total", portfolio_account_id: "pp-warchest" },
                        { key: "loans_primary", budget: "primary", metric: "account_balances", portfolio_account_id: "pp-loan", actual_account_ids: ["loan-a", "loan-b", "loan-c"] },
                    ],
                }) +
                "\n```\n",
        );
        const registry = makeRegistry(bridge, file);
        // A budget outage is per-target now, so it is reported on the targets
        // that needed it instead of aborting the whole payload.
        const originalFetch = globalThis.fetch;
        globalThis.fetch = vi.fn().mockRejectedValue(new Error("HTTP 500: boom"));
        try {
            const result = await registry._computeSyncAll();
            expect(result.error).toBeUndefined();
            expect(
                result.sync_targets.filter((t) => t.error === "Budget data unavailable"),
            ).toHaveLength(3);
            // The leg that already ran must survive. (A failed pull now
            // aborts sync-all before targets; covered in loan-sync-147.)
            expect(result.pull).toEqual({
                status: "ok",
                detail: "downloaded",
            });
            expect(result).toHaveProperty("flex_pull");
            expect(result).toHaveProperty("flex_import");
            // And the renderer must say so for each affected target.
            const out = formatSyncResult(result);
            expect(out).toContain("Budget data unavailable");
        } finally {
            globalThis.fetch = originalFetch;
        }
    }, 20000);
});

// The push must never replace a Portfolio file that changed in OneDrive after
// this tracker downloaded it (for example, saved in Portfolio Performance
// while a sync was running). Real files in a temp folder, a fake Graph server.
const fast = { retryDelays: [1, 1] };

describe("pushToOneDrive when the OneDrive file may have changed", () => {
    let dir, file, remote, version, beforePut, uploads;

    const json = (body) => ({ ok: true, status: 200, json: async () => body });
    const save = (content) => {
        remote = content;
        version++;
    };
    const copies = () => readdirSync(dir).filter((n) => n.includes(".conflict-"));

    beforeEach(() => {
        dir = mkdtempSync(join(tmpdir(), "pp-conflict-"));
        file = join(dir, "Portfolio.portfolio");
        writeFileSync(join(dir, "token"), "refresh");
        vi.stubEnv("ONEDRIVE_REFRESH_TOKEN_PATH", join(dir, "token"));
        vi.stubEnv("ONEDRIVE_CLIENT_ID", "client");
        vi.stubEnv("PP_XML_PATH", file);
        remote = "v1";
        version = 1;
        uploads = 0;
        beforePut = () => {};
        vi.stubGlobal("fetch", async (url, init = {}) => {
            if (url.includes("/oauth2/")) return json({ access_token: "t" });
            if (url.endsWith("root:/Portfolio")) {
                return json({ remoteItem: { id: "f", parentReference: { driveId: "d" } } });
            }
            if (url.includes("/children")) {
                return json({
                    value: [{
                        name: "Portfolio.portfolio",
                        eTag: `"${version}"`,
                        "@microsoft.graph.downloadUrl": "https://dl.example.com/pp",
                    }],
                });
            }
            if (url === "https://dl.example.com/pp") {
                return { ok: true, arrayBuffer: async () => new TextEncoder().encode(remote).buffer };
            }
            if (init.method === "PUT") {
                uploads++;
                const after = beforePut();
                if (init.headers["If-Match"] !== `"${version}"`) {
                    return { ok: false, status: 412, text: async () => "changed" };
                }
                save(init.body.toString());
                after?.();
                return json({ name: "Portfolio.portfolio" });
            }
            throw new Error(`unexpected ${url}`);
        });
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        vi.unstubAllEnvs();
        rmSync(dir, { recursive: true, force: true });
    });

    it("uploads when nothing changed, and again after its own upload", async () => {
        await pullFromOneDrive();
        writeFileSync(file, "v1+tracker");
        expect((await pushToOneDrive(file, fast)).success).toBe(true);
        writeFileSync(file, "v1+tracker+more");
        expect((await pushToOneDrive(file, fast)).success).toBe(true);
        expect(remote).toBe("v1+tracker+more");
        expect(copies()).toEqual([]);
    });

    it("leaves a newer OneDrive file alone and keeps the tracker's version", async () => {
        await pullFromOneDrive();
        writeFileSync(file, "v1+tracker");
        save("v1+user");
        const res = await pushToOneDrive(file, fast);
        expect(res).toMatchObject({ success: false, conflict: true });
        expect(res.error).toContain("changed in OneDrive");
        expect(remote).toBe("v1+user");
        expect(uploads).toBe(0);
        expect(copies()).toHaveLength(1);
        expect(readFileSync(join(dir, copies()[0]), "utf8")).toBe("v1+tracker");
    });

    it("refuses when it does not know which version the local file came from", async () => {
        writeFileSync(file, "old local");
        expect((await pushToOneDrive(file, fast)).conflict).toBe(true);
        expect(remote).toBe("v1");
    });

    it("catches a save that lands between the check and the upload", async () => {
        await pullFromOneDrive();
        writeFileSync(file, "v1+tracker");
        beforePut = () => {
            beforePut = () => {};
            save("v1+user");
        };
        expect((await pushToOneDrive(file, fast)).conflict).toBe(true);
        expect(remote).toBe("v1+user");
    });

    it("still uploads when only the file's metadata changed", async () => {
        await pullFromOneDrive();
        writeFileSync(file, "v1+tracker");
        beforePut = () => {
            beforePut = () => {};
            version++;
        };
        expect((await pushToOneDrive(file, fast)).success).toBe(true);
        expect(remote).toBe("v1+tracker");
    });

    it("does not mistake its own upload for a conflict when the reply was lost", async () => {
        await pullFromOneDrive();
        writeFileSync(file, "v1+tracker");
        beforePut = () => () => {
            throw new TypeError("fetch failed");
        };
        expect((await pushToOneDrive(file, fast)).success).toBe(true);
        expect(uploads).toBe(1);
        expect(copies()).toEqual([]);
    });

    it("after a conflict the next pull works and a dropped trade can be entered again", async () => {
        const bridge = new PpJavaBridge("/nonexistent.jar", file);
        let n = 0;
        bridge._runCommand = async () => {
            writeFileSync(file, `v1+trade${++n}`);
            return { status: "inserted", transaction_id: `tx-${n}` };
        };
        const rows = new Map();
        const dedup = {
            check: (...a) => rows.has(a.join("|")),
            record: (d, c, acc, id, ...rest) => rows.set([d, c, acc, ...rest].join("|"), id),
            removeByCorrelationId: (id) => rows.forEach((v, k) => v === id && rows.delete(k)),
        };
        const registry = new ToolRegistry({ ppXmlPath: file }, dedup, null, bridge);
        const trade = { type: "Buy", date: "2026-01-02", account_id: "a", security_id: "s", shares: 1, price: 10 };

        await bridge.pull();
        await registry.executeTool("insert_pp_transaction", { ...trade });
        save("v1+user");
        expect(await bridge.push()).toMatchObject({ status: "error", conflict: true });
        expect((await bridge.pull()).status).toBe("ok");
        expect(readFileSync(file, "utf8")).toBe("v1+user");

        expect((await registry.executeTool("insert_pp_transaction", { ...trade })).status).toBe("inserted");
        expect((await bridge.push()).status).toBe("ok");
        expect((await registry.executeTool("insert_pp_transaction", { ...trade })).status).toBe("duplicate");
    });
});
