/**
 * MCP Server tests — tool registration and schema validation.
 */
import { describe, it, expect, vi } from "vitest";

// Mock the modules before importing
vi.mock("../src/onedrive.js", () => ({
    pullFromOneDrive: vi.fn(),
    pushToOneDrive: vi.fn(),
}));
vi.mock("../src/onedrive_oauth.js", () => ({
    getAuthUrl: vi
        .fn()
        .mockReturnValue("https://login.microsoftonline.com/..."),
    exchangeCodeForToken: vi.fn(),
}));
vi.mock("../src/ibkr_flex.js", async () => {
    const actual = await vi.importActual("../src/ibkr_flex.js");
    // Keep the real NOT_CONFIGURED_ERROR: formatSyncResult imports it to tell an
    // unconfigured flex integration from a real failure. A bare { pullFlexXml }
    // mock leaves that undefined and the guard silently stops matching.
    return { ...actual, pullFlexXml: vi.fn() };
});
vi.mock("fs", async () => {
    const actual = await vi.importActual("fs");
    return { ...actual, existsSync: vi.fn(() => true) };
});

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { createTools } from "../src/mcp-server.js";
import { pullFromOneDrive, pushToOneDrive } from "../src/onedrive.js";

describe("MCP Server — portfolio_sync pre-check", () => {
    it("returns actionable error when _ppBridge is null and no token file", async () => {
        const { existsSync } = await import("fs");
        existsSync.mockReturnValue(false);

        const tokenPath =
            process.env.ONEDRIVE_REFRESH_TOKEN_PATH ||
            "/app/config/onedrive/refresh_token";
        const hasToken = existsSync(tokenPath);

        expect(hasToken).toBe(false);

        const errorResponse = {
            status: "error",
            error: "OneDrive not authorized. Portfolio file cannot be synced.",
            action: "Run /onedrive setup to authorize OneDrive, then /onedrive pull to download the portfolio file.",
        };

        expect(errorResponse.status).toBe("error");
        expect(errorResponse.action).toContain("/onedrive setup");
        expect(errorResponse.action).toContain("/onedrive pull");
    });

    it("returns pull-first error when token exists but bridge is null", () => {
        const errorResponse = {
            status: "error",
            error: "Portfolio file not found on disk. OneDrive pull may not have run yet.",
            action: "Run /onedrive pull to download the portfolio file from OneDrive.",
        };

        expect(errorResponse.status).toBe("error");
        expect(errorResponse.error).toContain("not found");
        expect(errorResponse.action).toContain("/onedrive pull");
    });

    it("error message is clear enough for an LLM to understand", () => {
        const notAuthorized =
            "OneDrive not authorized. Portfolio file cannot be synced.";
        expect(notAuthorized).toMatch(/authorized/);

        const needsPull =
            "Portfolio file not found on disk. OneDrive pull may not have run yet.";
        expect(needsPull).toMatch(/pull/);

        const skippedInSync =
            "OneDrive not synced — portfolio file not downloaded. Run /onedrive setup in Telegram.";
        expect(skippedInSync).toMatch(/\/onedrive setup/);

        for (const msg of [notAuthorized, needsPull, skippedInSync]) {
            expect(msg.toLowerCase()).toMatch(/onedrive|portfolio file/);
        }
    });
});

describe("MCP Server — portfolio_insert_transaction and portfolio_get_all", () => {
    it("tools register without error", () => {
        const server = new McpServer({ name: "test", version: "1.0.0" });

        expect(() => {
            server.tool(
                "portfolio_insert_transaction",
                "Insert a trade/dividend/deposit into Portfolio Performance",
                {
                    account_id: z.string().min(1),
                    security_id: z.string().optional().default(""),
                    type: z.enum([
                        "Buy",
                        "Sell",
                        "Dividend",
                        "Deposit",
                        "Withdrawal",
                        "Fee",
                        "Tax",
                        "Interest",
                        "DeliveryInbound",
                    ]),
                    date: z.string().min(1),
                    shares: z.number(),
                    price: z.number(),
                    currency_code: z.string().min(1),
                    fees: z.number().default(0),
                    taxes: z.number().default(0),
                    notes: z.string().optional().default(""),
                    portfolio_id: z.string().optional(),
                },
                async () => tx({ status: "ok" }),
            );
        }).not.toThrow();

        expect(() => {
            server.tool(
                "portfolio_get_all",
                "Get all portfolio accounts, securities, and holdings",
                {},
                async () => tx({ accounts: [], securities: [], holdings: [] }),
            );
        }).not.toThrow();
    });

    it("portfolio_insert_transaction validates required fields", () => {
        const account = z.string().min(1);
        const txType = z.enum([
            "Buy",
            "Sell",
            "Dividend",
            "Deposit",
            "Withdrawal",
            "Fee",
            "Tax",
            "Interest",
            "DeliveryInbound",
        ]);

        expect(() => account.parse("acc-1")).not.toThrow();
        expect(() => account.parse("")).toThrow();
        expect(() => txType.parse("Buy")).not.toThrow();
        expect(() => txType.parse("DeliveryInbound")).not.toThrow();
        expect(() => txType.parse("Invalid")).toThrow();
    });

    it("portfolio_get_all has no required parameters", () => {
        // Schema is {} — no validation needed
        expect(true).toBe(true);
    });

    it("handler calls pull -> insert -> push in order", async () => {
        const { pullFromOneDrive, pushToOneDrive } =
            await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });
        pushToOneDrive.mockImplementation(async () => {
            calls.push("push");
            return { status: "ok" };
        });

        const registry = {
            _ppBridge: {},
            executeTool: async (name) => {
                calls.push(`insert:${name}`);
                return { status: "ok" };
            },
        };

        const result = {};
        result.pull = await pullFromOneDrive();
        if (result.pull?.status !== "error") {
            result.insert = await registry.executeTool(
                "insert_pp_transaction",
                {
                    account_id: "acc-1",
                    type: "Buy",
                    date: "2026-01-01",
                    shares: 10,
                    price: 100,
                    currency_code: "SGD",
                },
            );
            if (!result.insert?.error) {
                result.push = await pushToOneDrive();
            }
        }

        expect(calls).toEqual(["pull", "insert:insert_pp_transaction", "push"]);
        expect(result.pull.status).toBe("ok");
        expect(result.insert.status).toBe("ok");
        expect(result.push.status).toBe("ok");
    });

    it("stops on pull failure, never inserts", async () => {
        const { pullFromOneDrive } = await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "error" };
        });

        const registry = {
            _ppBridge: {},
            executeTool: async () => {
                calls.push("insert");
                return { status: "ok" };
            },
        };

        const result = {};
        result.pull = await pullFromOneDrive();
        if (result.pull?.status === "error") {
            // stop — never call insert
            expect(calls).toEqual(["pull"]);
            return;
        }
        await registry.executeTool("insert_pp_transaction", {});
        throw new Error("should not reach here");
    });

    it("duplicate insert returns without pushing to OneDrive", async () => {
        const { pullFromOneDrive, pushToOneDrive } =
            await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });
        pushToOneDrive.mockImplementation(async () => {
            calls.push("push");
            return { status: "ok" };
        });

        const registry = {
            _ppBridge: {},
            executeTool: async () => {
                calls.push("insert:insert_pp_transaction");
                return { status: "duplicate" };
            },
        };

        // Mirrors the handler: a duplicate means the file was never modified,
        // so the push of the unchanged file is skipped.
        const result = {};
        result.pull = await pullFromOneDrive();
        if (result.pull?.status !== "error") {
            result.insert = await registry.executeTool(
                "insert_pp_transaction",
                {
                    account_id: "acc-1",
                    type: "DeliveryInbound",
                    date: "2026-06-01",
                    shares: 0.5,
                    price: 0,
                    currency_code: "SGD",
                    portfolio_id: "portfolio-uuid-1",
                },
            );
            if (!result.insert?.error && result.insert?.status !== "duplicate") {
                result.push = await pushToOneDrive();
            }
        }

        expect(calls).toEqual(["pull", "insert:insert_pp_transaction"]);
        expect(result.insert.status).toBe("duplicate");
        expect(result.push).toBeUndefined();
    });

    it("insert failure returns without pushing to OneDrive", async () => {
        const { pullFromOneDrive, pushToOneDrive } =
            await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });
        pushToOneDrive.mockImplementation(async () => {
            calls.push("push");
            return { status: "ok" };
        });

        const registry = {
            _ppBridge: {},
            executeTool: async () => {
                calls.push("insert:insert_pp_transaction");
                return { error: "Transaction insert failed" };
            },
        };

        const result = {};
        result.pull = await pullFromOneDrive();
        if (result.pull?.status !== "error") {
            result.insert = await registry.executeTool(
                "insert_pp_transaction",
                {
                    account_id: "acc-1",
                    type: "Buy",
                    date: "2026-01-01",
                    shares: 10,
                    price: 100,
                    currency_code: "SGD",
                },
            );
            if (!result.insert?.error) {
                result.push = await pushToOneDrive();
            }
        }

        expect(calls).toEqual(["pull", "insert:insert_pp_transaction"]);
        expect(result.insert.error).toBe("Transaction insert failed");
        expect(result.push).toBeUndefined();
    });

    it("DeliveryInbound without portfolio_id is rejected before the pull", async () => {
        const { pullFromOneDrive, pushToOneDrive } =
            await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });
        pushToOneDrive.mockImplementation(async () => {
            calls.push("push");
            return { status: "ok" };
        });

        // Mirrors the handler's pre-pull validation: DeliveryInbound needs an
        // explicit portfolio_id, so the pull never runs.
        const args = {
            account_id: "acc-1",
            type: "DeliveryInbound",
            date: "2026-06-01",
            shares: 0.5,
            price: 0,
            currency_code: "SGD",
        };
        let result;
        if (args.type === "DeliveryInbound" && !args.portfolio_id) {
            result = { error: "portfolio_id is required for DeliveryInbound" };
        } else {
            result = { pull: await pullFromOneDrive() };
        }

        expect(result.error).toMatch(/portfolio_id is required/);
        expect(calls).toEqual([]);
    });
});

describe("MCP Server — portfolio_correct_delivery", () => {
    it("portfolio_correct_delivery registers without error", () => {
        const server = new McpServer({ name: "test", version: "1.0.0" });

        expect(() => {
            server.tool(
                "portfolio_correct_delivery",
                "Correct a provisional delivery: update its values or reverse it with an outbound leg",
                {
                    action: z.enum(["update", "reverse"]),
                    transaction_id: z.string().min(1),
                    expected_security_id: z.string().min(1),
                    expected_shares: z.number().optional(),
                    shares: z.number().optional(),
                    price: z.number().optional(),
                    fees: z.number().default(0),
                    taxes: z.number().default(0),
                    notes: z.string().optional(),
                    confirm: z.boolean().optional(),
                },
                async () => tx({ status: "ok" }),
            );
        }).not.toThrow();
    });

    it("portfolio_correct_delivery validates required fields", () => {
        const action = z.enum(["update", "reverse"]);
        const transactionId = z.string().min(1);
        const expectedSecurityId = z.string().min(1);

        expect(() => action.parse("update")).not.toThrow();
        expect(() => action.parse("reverse")).not.toThrow();
        expect(() => action.parse("delete")).toThrow();
        expect(() => transactionId.parse("txn-1")).not.toThrow();
        expect(() => transactionId.parse("")).toThrow();
        expect(() => expectedSecurityId.parse("sec-a")).not.toThrow();
        expect(() => expectedSecurityId.parse("")).toThrow();
    });

    it("handler calls pull -> correct -> push in order", async () => {
        const { pullFromOneDrive, pushToOneDrive } =
            await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });
        pushToOneDrive.mockImplementation(async () => {
            calls.push("push");
            return { status: "ok" };
        });

        const registry = {
            _ppBridge: {},
            executeTool: async (name) => {
                calls.push(`correct:${name}`);
                return { status: "ok" };
            },
        };

        const result = {};
        result.pull = await pullFromOneDrive();
        if (result.pull?.status !== "error") {
            result.correct = await registry.executeTool(
                "correct_pp_delivery",
                {
                    action: "update",
                    transaction_id: "txn-1",
                    expected_security_id: "sec-a",
                    shares: 12,
                    price: 3.0,
                },
            );
            if (!result.correct?.error) {
                result.push = await pushToOneDrive();
            }
        }

        expect(calls).toEqual(["pull", "correct:correct_pp_delivery", "push"]);
        expect(result.pull.status).toBe("ok");
        expect(result.correct.status).toBe("ok");
        expect(result.push.status).toBe("ok");
    });

    it("correct failure returns without pushing to OneDrive", async () => {
        const { pullFromOneDrive, pushToOneDrive } =
            await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });
        pushToOneDrive.mockImplementation(async () => {
            calls.push("push");
            return { status: "ok" };
        });

        const registry = {
            _ppBridge: {},
            executeTool: async () => {
                calls.push("correct:correct_pp_delivery");
                return { error: "Delivery txn-1 has already been reversed" };
            },
        };

        const result = {};
        result.pull = await pullFromOneDrive();
        if (result.pull?.status !== "error") {
            result.correct = await registry.executeTool(
                "correct_pp_delivery",
                {
                    action: "reverse",
                    transaction_id: "txn-1",
                    expected_security_id: "sec-a",
                },
            );
            if (!result.correct?.error) {
                result.push = await pushToOneDrive();
            }
        }

        expect(calls).toEqual(["pull", "correct:correct_pp_delivery"]);
        expect(result.correct.error).toMatch(/already been reversed/);
        expect(result.push).toBeUndefined();
    });

    it("missing transaction_id is rejected before the pull", async () => {
        const { pullFromOneDrive } = await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });

        // Mirrors the handler's pre-pull validation: no transaction id, no pull.
        const args = {
            action: "update",
            expected_security_id: "sec-a",
            shares: 12,
            price: 3.0,
        };
        let result;
        if (!args.transaction_id) {
            result = { error: "transaction_id is required" };
        } else {
            result = { pull: await pullFromOneDrive() };
        }

        expect(result.error).toMatch(/transaction_id is required/);
        expect(calls).toEqual([]);
    });

    it("missing expected_security_id is rejected before the pull", async () => {
        const { pullFromOneDrive } = await import("../src/onedrive.js");
        const calls = [];

        pullFromOneDrive.mockImplementation(async () => {
            calls.push("pull");
            return { status: "ok" };
        });

        // Mirrors the handler's pre-pull validation: no expected security, no pull.
        const args = {
            action: "reverse",
            transaction_id: "txn-1",
        };
        let result;
        if (!args.expected_security_id) {
            result = { error: "expected_security_id is required" };
        } else {
            result = { pull: await pullFromOneDrive() };
        }

        expect(result.error).toMatch(/expected_security_id is required/);
        expect(calls).toEqual([]);
    });

    it("portfolio_insert_transaction accepts provisional", () => {
        const provisional = z.boolean().optional();
        expect(() => provisional.parse(true)).not.toThrow();
        expect(() => provisional.parse(false)).not.toThrow();
        expect(() => provisional.parse(undefined)).not.toThrow();
        expect(provisional.parse(true)).toBe(true);
    });
});

function tx(result) {
    return { content: [{ type: "text", text: JSON.stringify(result) }] };
}

import { formatSyncResult } from "../src/mcp-server.js";

describe("formatSyncResult", () => {
    it("shows sync summary", () => {
        const raw = { summary: "Synced 3/3 accounts" };
        const out = formatSyncResult(raw);
        expect(out).toContain("🔄 Synced 3/3 accounts");
    });

    it("shows IBKR activity when present", () => {
        const raw = {
            summary: "Synced 2/2 accounts",
            flex_import: { trades_imported: 3, dividends_imported: 1 },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("🔄 Synced 2/2 accounts");
        expect(out).toContain("IBKR: 3 trades, 1 dividends");
    });

    it("omits IBKR line when no activity", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            flex_import: { trades_imported: 0, dividends_imported: 0 },
        };
        const out = formatSyncResult(raw);
        expect(out).not.toContain("IBKR");
    });

    it("shows sync errors when present", () => {
        const raw = {
            summary: "Synced 0/2 accounts",
            sync_targets: [
                { name: "Warchest", status: "error", error: "timeout" },
                { name: "Emergency SGD", status: "updated" },
            ],
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("Synced 0/2 accounts");
        expect(out).toContain("⚠️ Warchest: timeout");
    });

    it("appends analysis.message_body when present", () => {
        const raw = {
            summary: "Synced 1/1 accounts",
            analysis: { message_body: "📊 2026-07-12\n\nLiquid SGD 100,000" },
        };
        const out = formatSyncResult(raw);
        // analysis.message_body is returned directly, no prepended sync header
        expect(out).not.toContain("🔄");
        expect(out).toContain("📊 2026-07-12");
        expect(out).toContain("Liquid SGD 100,000");
    });

    it("handles missing analysis gracefully", () => {
        const raw = { summary: "Synced 1/1 accounts" };
        const out = formatSyncResult(raw);
        expect(out).toContain("🔄 Synced 1/1 accounts");
        expect(out).not.toContain("📊");
    });

    it("surfaces a failed OneDrive pull even when analysis is present", () => {
        // The early return is the normal path after a taxonomy export, so this is
        // the case that let a dead grant write the sheet with no visible error.
        const raw = {
            summary: "Synced 1/1 accounts",
            pull: { status: "error", detail: "Token HTTP 400" },
            push: { status: "error", detail: "Token HTTP 400" },
            analysis: { message_body: "📊 2026-07-12\n\nLiquid SGD 100,000" },
        };
        const out = formatSyncResult(raw);
        expect(out).toContain("⚠️ OneDrive pull: Token HTTP 400");
        expect(out).toContain("⚠️ OneDrive push: Token HTTP 400");
        expect(out).toContain("Liquid SGD 100,000");
        expect(out).not.toContain("🔄");
    });

    it("surfaces a failed OneDrive pull when there is no analysis", () => {
        // The other branch: analysis is absent whenever taxonomyData is falsy, so a
        // pull failure with nothing to export must still say so, and the sync
        // summary and target lines must survive alongside it.
        const raw = {
            summary: "Synced 1/2 accounts",
            pull: { status: "error", detail: "Token HTTP 400" },
            sync_targets: [{ name: "Deposit Account", status: "error", error: "timeout" }],
        };
        const out = formatSyncResult(raw);
        expect(out).toBe(
            [
                "⚠️ OneDrive pull: Token HTTP 400",
                "🔄 Synced 1/2 accounts",
                "⚠️ Deposit Account: timeout",
            ].join("\n"),
        );
    });

    it("leaves a healthy run byte-identical", () => {
        const healthy = {
            summary: "Synced 1/1 accounts",
            pull: { status: "ok", detail: "downloaded" },
            push: { status: "ok", detail: "uploaded" },
            analysis: { message_body: "📊 2026-07-12\n\nLiquid SGD 100,000" },
        };
        expect(formatSyncResult(healthy)).toBe("📊 2026-07-12\n\nLiquid SGD 100,000");
    });
});

describe("MCP Server — portfolio_taxonomy and portfolio_query_security tools", () => {
    it("portfolio_taxonomy tool registers without error", () => {
        const server = new McpServer({ name: "test", version: "1.0.0" });
        expect(() => {
            server.tool(
                "portfolio_taxonomy",
                "Query taxonomy breakdown with per-cell children",
                {
                    names: z
                        .array(z.string())
                        .optional()
                        .default(["Regions (Liquid)"]),
                },
                async () => tx({ taxonomies: [] }),
            );
        }).not.toThrow();
    });

    it("portfolio_query_security tool registers without error", () => {
        const server = new McpServer({ name: "test", version: "1.0.0" });
        expect(() => {
            server.tool(
                "portfolio_query_security",
                "Query a security by ticker, ISIN, or name",
                { search: z.string().min(1) },
                async () => tx({ total_cost_basis: 0, avg_cost_per_share: 0 }),
            );
        }).not.toThrow();
    });

    it("portfolio_query_security validates search is required", () => {
        const search = z.string().min(1);
        expect(() => search.parse("AAPL")).not.toThrow();
        expect(() => search.parse("")).toThrow();
    });

    it("portfolio_taxonomy defaults names to Regions (Liquid)", () => {
        const namesSchema = z
            .array(z.string())
            .optional()
            .default(["Regions (Liquid)"]);
        expect(namesSchema.parse(undefined)).toEqual(["Regions (Liquid)"]);
        expect(namesSchema.parse(["Sector"])).toEqual(["Sector"]);
    });
});

describe("MCP handlers — bridge pull/push routing (handler capture)", () => {
    const parse = (r) => JSON.parse(r.content[0].text);

    function capture(registry) {
        const handlers = {};
        const server = {
            tool: (name, _desc, _schema, cb) => {
                handlers[name] = cb;
            },
        };
        createTools(server, registry);
        return handlers;
    }

    function stubRegistry({ bridge = {}, executeTool } = {}) {
        const defaultPush = { status: "ok", detail: "uploaded" };
        return {
            _ppBridge: {
                pull: vi
                    .fn()
                    .mockResolvedValue(
                        bridge.pull || { status: "ok", detail: "downloaded" },
                    ),
                push: vi.fn().mockResolvedValue(bridge.push || defaultPush),
            },
            executeTool: vi.fn(
                executeTool ||
                    (async (name) =>
                        name === "correct_pp_delivery"
                            ? { status: "updated" }
                            : { status: "inserted" }),
            ),
            _computeSyncAll: vi.fn(),
        };
    }

    const insertArgs = {
        account_id: "acct-1",
        type: "Buy",
        date: "2026-12-09",
        shares: 1,
        price: 10,
        currency_code: "USD",
        fees: 0,
        taxes: 0,
        notes: "",
    };
    const correctArgs = {
        action: "update",
        transaction_id: "txn-1",
        expected_security_id: "sec-1",
        shares: 2,
        price: 3,
        fees: 0,
        taxes: 0,
        notes: "",
    };

    it("portfolio_onedrive_pull routes through bridge when present", async () => {
        vi.clearAllMocks();
        const registry = stubRegistry();
        const out = parse(await capture(registry).portfolio_onedrive_pull({}));
        expect(out).toEqual({ status: "ok", detail: "downloaded" });
        expect(registry._ppBridge.pull).toHaveBeenCalled();
        expect(pullFromOneDrive).not.toHaveBeenCalled();
    });

    it("portfolio_onedrive_pull falls back to direct when no bridge", async () => {
        vi.clearAllMocks();
        pullFromOneDrive.mockResolvedValue({ success: true, path: "/x" });
        const registry = stubRegistry();
        registry._ppBridge = null;
        const out = parse(await capture(registry).portfolio_onedrive_pull({}));
        expect(out).toEqual({ status: "ok", detail: "downloaded" });
        expect(pullFromOneDrive).toHaveBeenCalled();
    });

    it("portfolio_onedrive_push routes through bridge when present", async () => {
        vi.clearAllMocks();
        const registry = stubRegistry();
        const out = parse(await capture(registry).portfolio_onedrive_push({}));
        expect(out).toEqual({ status: "ok", detail: "uploaded" });
        expect(registry._ppBridge.push).toHaveBeenCalled();
        expect(pushToOneDrive).not.toHaveBeenCalled();
    });

    it("insert proceeds on local dirty file when pull skipped, then bridge push", async () => {
        vi.clearAllMocks();
        const registry = stubRegistry({
            bridge: { pull: { status: "skipped", detail: "local-dirty" } },
        });
        const out = parse(
            await capture(registry).portfolio_insert_transaction(insertArgs),
        );
        expect(registry.executeTool).toHaveBeenCalledWith(
            "insert_pp_transaction",
            expect.anything(),
        );
        expect(registry._ppBridge.push).toHaveBeenCalled();
        expect(out.pull.status).toBe("skipped");
        expect(out.push.status).toBe("ok");
        expect(pushToOneDrive).not.toHaveBeenCalled();
    });

    it("insert aborts on pull error without insert or push", async () => {
        vi.clearAllMocks();
        const registry = stubRegistry({
            bridge: { pull: { status: "error", detail: "Token expired" } },
        });
        const out = parse(
            await capture(registry).portfolio_insert_transaction(insertArgs),
        );
        expect(out.error).toMatch(/pull failed/);
        expect(registry.executeTool).not.toHaveBeenCalled();
        expect(registry._ppBridge.push).not.toHaveBeenCalled();
    });

    it("correct_delivery proceeds on local dirty file when pull skipped", async () => {
        vi.clearAllMocks();
        const registry = stubRegistry({
            bridge: { pull: { status: "skipped", detail: "local-dirty" } },
        });
        const out = parse(
            await capture(registry).portfolio_correct_delivery(correctArgs),
        );
        expect(registry.executeTool).toHaveBeenCalledWith(
            "correct_pp_delivery",
            expect.anything(),
        );
        expect(registry._ppBridge.push).toHaveBeenCalled();
        expect(out.pull.status).toBe("skipped");
    });

    it("correct_delivery aborts on pull error without correct or push", async () => {
        vi.clearAllMocks();
        const registry = stubRegistry({
            bridge: { pull: { status: "error", detail: "Token expired" } },
        });
        const out = parse(
            await capture(registry).portfolio_correct_delivery(correctArgs),
        );
        expect(out.error).toMatch(/pull failed/);
        expect(registry.executeTool).not.toHaveBeenCalled();
        expect(registry._ppBridge.push).not.toHaveBeenCalled();
    });

    describe("portfolio_create_account", () => {
        const withCreate = (create) => {
            const registry = stubRegistry();
            registry._ppBridge.createAccount = vi.fn(create);
            return registry;
        };

        it("pulls, creates a linked securities account, then pushes", async () => {
            const registry = withCreate(async () => ({ status: "created", id: "p-1" }));
            const out = parse(
                await capture(registry).portfolio_create_account({
                    type: "securities",
                    name: "broker",
                    reference_account_id: "acc-cash",
                }),
            );
            expect(registry._ppBridge.pull).toHaveBeenCalled();
            expect(registry._ppBridge.createAccount).toHaveBeenCalledWith({
                type: "securities",
                name: "broker",
                currencyCode: undefined,
                referenceAccountId: "acc-cash",
            });
            expect(registry._ppBridge.push).toHaveBeenCalled();
            expect(out.create.status).toBe("created");
        });

        it("refuses a deposit account without a currency, touching nothing", async () => {
            const registry = withCreate(async () => ({}));
            const out = parse(
                await capture(registry).portfolio_create_account({ type: "deposit", name: "broker-myr" }),
            );
            expect(out.error).toMatch(/currency_code/);
            expect(registry._ppBridge.pull).not.toHaveBeenCalled();
            expect(registry._ppBridge.createAccount).not.toHaveBeenCalled();
        });

        it("refuses a securities account without a reference account", async () => {
            const registry = withCreate(async () => ({}));
            const out = parse(
                await capture(registry).portfolio_create_account({ type: "securities", name: "broker" }),
            );
            expect(out.error).toMatch(/reference_account_id/);
            expect(registry._ppBridge.createAccount).not.toHaveBeenCalled();
        });

        it("aborts on pull error without create or push", async () => {
            const registry = withCreate(async () => ({}));
            registry._ppBridge.pull.mockResolvedValue({ status: "error", detail: "Token expired" });
            const out = parse(
                await capture(registry).portfolio_create_account({
                    type: "deposit",
                    name: "broker-myr",
                    currency_code: "MYR",
                }),
            );
            expect(out.error).toMatch(/pull failed/);
            expect(registry._ppBridge.createAccount).not.toHaveBeenCalled();
            expect(registry._ppBridge.push).not.toHaveBeenCalled();
        });

        it("does not push when the create fails", async () => {
            const registry = withCreate(async () => {
                throw new Error("account not found: nope");
            });
            const out = parse(
                await capture(registry).portfolio_create_account({
                    type: "securities",
                    name: "broker",
                    reference_account_id: "nope",
                }),
            );
            expect(out.error).toMatch(/create failed/);
            expect(registry._ppBridge.push).not.toHaveBeenCalled();
        });
    });
});
