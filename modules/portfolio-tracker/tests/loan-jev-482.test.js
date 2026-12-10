import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { mkdtempSync, readFileSync, rmSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import { createHmac } from "node:crypto";
import { Config } from "../src/config.js";
import { ToolRegistry } from "../src/tools.js";
import { formatSyncResult } from "../src/mcp-server.js";
import {
    LoanAccountStore,
    classifyLoanAccount,
    createLoanAnswerHandler,
    sendLoanOffer,
    signLoanAnswer,
} from "../src/loan-accounts.js";

vi.mock("../src/ibkr_flex.js", () => ({
    pullFlexXml: vi.fn().mockResolvedValue({ success: false, skipped: true }),
    NOT_CONFIGURED_ERROR: "Not configured",
}));
import { pullFlexXml } from "../src/ibkr_flex.js";

const dirs = [];
const sentOffers = [];
let jevCalls = 0;

// Per-account-name JEV profiles: default confident by name keywords.
function jevAnswerFor(state) {
    const text = String(state);
    if (/Mystery Pot/.test(text)) {
        return { choice: "LOAN", confidence: 0.5, probabilities: { LOAN: 0.5, "NOT A LOAN": 0.45, "NONE OF THESE": 0.05 }, evidence: 0.5 };
    }
    if (/Invest/.test(text)) {
        return { choice: "NOT A LOAN", confidence: 0.96, probabilities: { LOAN: 0.03, "NOT A LOAN": 0.96, "NONE OF THESE": 0.01 }, evidence: 0.92 };
    }
    return { choice: "LOAN", confidence: 0.95, probabilities: { LOAN: 0.95, "NOT A LOAN": 0.04, "NONE OF THESE": 0.01 }, evidence: 0.9 };
}

function stubFetch({ accounts, balances, failBalanceFor = null, failOfferSend = false }) {
    vi.stubGlobal("fetch", vi.fn(async (url, opts = {}) => {
        const u = new URL(url);
        if (u.host === "api.typesafe.ai") {
            jevCalls++;
            const body = JSON.parse(opts.body);
            const profile = jevAnswerFor(body.state);
            const questions = body.questions || {};
            const answers = {};
            for (const [key, q] of Object.entries(questions)) {
                if (q.type === "choice") {
                    answers[key] = { choice: profile.choice, confidence: profile.confidence, probabilities: profile.probabilities };
                } else if (q.type === "noul") {
                    answers[key] = { noul: profile.evidence };
                }
            }
            return { ok: true, status: 200, json: async () => ({ answers }) };
        }
        if (u.host === "hermes.test") {
            sentOffers.push({ url: String(url), headers: opts.headers, body: opts.body });
            if (failOfferSend) return { ok: false, status: 503, text: async () => "down" };
            return { ok: true, status: 200, json: async () => ({}) };
        }
        if (u.pathname === "/budget-12m") {
            return { ok: true, status: 200, json: async () => ({ emergency_total: 1000, investment_total: 2000 }) };
        }
        if (u.pathname === "/accounts") {
            return { ok: true, status: 200, json: async () => accounts };
        }
        if (u.pathname.startsWith("/accounts/balance/")) {
            const id = u.pathname.split("/").pop();
            if (id === failBalanceFor) throw new Error("actual down");
            return { ok: true, status: 200, json: async () => ({ balance: balances[id] }) };
        }
        return { ok: false, status: 404, text: async () => "not found" };
    }));
}

function mappingFile(withIds) {
    const dir = mkdtempSync(join(tmpdir(), "portfolio-sync-targets-482-"));
    dirs.push(dir);
    const file = join(dir, "portfolio-sync-targets.md");
    const targets = [
        { key: "emergency_primary", budget: "primary", metric: "emergency_total", portfolio_account_id: "pp-emergency" },
        { key: "emergency_secondary", budget: "secondary", metric: "emergency_total", portfolio_account_id: "pp-secondary" },
        { key: "warchest_primary", budget: "primary", metric: "investment_total", portfolio_account_id: "pp-warchest" },
        { key: "loans_primary", budget: "primary", metric: "account_balances", portfolio_account_id: "pp-loan", ...(withIds ? { actual_account_ids: ["legacy"] } : {}) },
    ];
    writeFileSync(file, `# Sync targets\n\n\`\`\`json\n${JSON.stringify({ version: 1, targets })}\n\`\`\`\n`);
    return file;
}

function setup({ accounts, balances, failBalanceFor = null, failOfferSend = false, withIds = false, jevKey = "test-key" } = {}) {
    const dir = mkdtempSync(join(tmpdir(), "loan-store-482-"));
    dirs.push(dir);
    const storePath = join(dir, "loan-decisions.json");
    const config = new Config({
        DEEPSEEK_API_KEY: "test",
        ACTUAL_BUDGET_URL: "http://example.test",
        ACTUAL_BUDGET_PASSWORD: "test",
        ACTUAL_PRIMARY_BUDGET_FILE: "primary",
        ACTUAL_SECONDARY_BUDGET_FILE: "secondary",
        ONEDRIVE_CLIENT_ID: "test",
        PORTFOLIO_SYNC_TARGETS_FILE: mappingFile(withIds),
        ...(jevKey ? { JEV_API_KEY: jevKey } : {}),
        NOTIFY_URL: "http://hermes.test/webhooks/notify",
        HERMES_WEBHOOK_SECRET: "wh-secret",
        TELEGRAM_BOT_TOKEN: "test-token",
    });
    config.loanDecisionsPath = storePath;
    const current = { "pp-emergency": 0, "pp-secondary": 0, "pp-warchest": 0, "pp-loan": 0 };
    const bridge = {
        pull: vi.fn().mockResolvedValue({ status: "ok" }),
        push: vi.fn().mockResolvedValue({ status: "ok" }),
        getAccounts: vi.fn().mockResolvedValue([
            { id: "pp-emergency", currency: "SGD" },
            { id: "pp-secondary", currency: "MYR" },
            { id: "pp-warchest", currency: "SGD" },
            { id: "pp-loan", currency: "SGD" },
        ]),
        updateBalance: vi.fn(async ({ accountId, amount }) => {
            const cents = Math.round(amount * 100);
            const delta = cents - (current[accountId] ?? 0);
            current[accountId] = cents;
            return { status: delta ? "updated" : "unchanged", delta: delta / 100 };
        }),
        queryTaxonomies: vi.fn().mockResolvedValue({ taxonomies: [] }),
        getStatus: vi.fn().mockResolvedValue({ summary: { currencies: {}, equity_currencies: {} } }),
    };
    stubFetch({ accounts, balances, failBalanceFor, failOfferSend });
    const store = new LoanAccountStore(storePath);
    const registry = new ToolRegistry(config, null, null, bridge);
    registry.setLoanStore(store);
    vi.spyOn(registry, "_exportTaxonomiesToSheet").mockResolvedValue({ status: "skipped" });
    return { registry, store, storePath, bridge };
}

const loanTarget = (result) => result.sync_targets.find((i) => i.name === "Loan balance");

beforeEach(() => {
    pullFlexXml.mockResolvedValue({ success: false, skipped: true });
    sentOffers.length = 0;
    jevCalls = 0;
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

const ACCOUNTS = [
    { id: "newloan", name: "New Loan", offbudget: true },
    { id: "invest", name: "GXS Invest", offbudget: true },
    { id: "mystery", name: "Mystery Pot", offbudget: true },
    { id: "card", name: "Some Card", offbudget: false },
    { id: "closed", name: "Old Loan", offbudget: true, closed: true },
];
const BALANCES = { newloan: -1000000, invest: 771, mystery: -5000, card: -100, closed: -999 };

it("includes confident JEV loans, excludes confident not-loans and pending unsure accounts", async () => {
    const { registry, storePath } = setup({ accounts: ACCOUNTS, balances: BALANCES });
    const result = await registry._computeSyncAll();
    const t = loanTarget(result);
    expect(t.amount).toBe(-10000);
    expect(t.pending_accounts).toEqual(["Mystery Pot"]);
    expect(JSON.stringify(result.sync_targets)).not.toContain("newloan");
    const decisions = JSON.parse(readFileSync(storePath, "utf8"));
    expect(decisions.decisions.newloan).toMatchObject({ name: "New Loan", loan: true, source: "jev" });
    expect(decisions.decisions.invest).toMatchObject({ loan: false, source: "jev" });
    expect(decisions.decisions.mystery).toBeUndefined();
    // Offer sent once, to learning-offer route, V1+V2 headers, tap text.
    expect(sentOffers).toHaveLength(1);
    expect(sentOffers[0].url).toBe("http://hermes.test/webhooks/learning-offer");
    expect(sentOffers[0].headers["X-Webhook-Signature"]).toBeTruthy();
    expect(sentOffers[0].headers["X-Webhook-Signature-V2"]).toBeTruthy();
    expect(sentOffers[0].headers["X-Webhook-Timestamp"]).toBeTruthy();
    expect(sentOffers[0].body).toMatch(/Tap \/loan_[a-z0-9]{8} or \/notloan_[a-z0-9]{8}/);
    // Second run: decided accounts reused without JEV; only the still-unsure
    // Mystery Pot is re-classified (1 choice call, gated before noul).
    jevCalls = 0;
    const again = await registry._computeSyncAll();
    expect(loanTarget(again).amount).toBe(-10000);
    expect(sentOffers).toHaveLength(1);
    expect(jevCalls).toBe(1);
}, 20000);

it("accepts legacy wiki JSON with actual_account_ids and ignores it", async () => {
    const { registry } = setup({ accounts: ACCOUNTS, balances: BALANCES, withIds: true });
    const result = await registry._computeSyncAll();
    expect(loanTarget(result).amount).toBe(-10000);
}, 20000);

it("goes pending without a JEV key and never throws", async () => {
    const { registry } = setup({ accounts: ACCOUNTS, balances: BALANCES, jevKey: null });
    const result = await registry._computeSyncAll();
    expect(loanTarget(result).pending_accounts).toEqual(expect.arrayContaining(["New Loan", "Mystery Pot"]));
    expect(loanTarget(result).amount).toBe(0);
}, 20000);

it("resends the same offer after a failed send, then stops once sent", async () => {
    const one = [{ id: "mystery", name: "Mystery Pot", offbudget: true }];
    const { registry } = setup({ accounts: one, balances: { mystery: -5000 }, failOfferSend: true });
    await registry._computeSyncAll();
    expect(sentOffers).toHaveLength(1);
    const firstBody = sentOffers[0].body;
    // Webhook healthy on retry: same offer id resent.
    stubFetch({ accounts: one, balances: { mystery: -5000 } });
    await registry._computeSyncAll();
    expect(sentOffers).toHaveLength(2);
    expect(sentOffers[1].body).toBe(firstBody);
    await registry._computeSyncAll();
    expect(sentOffers).toHaveLength(2);
}, 20000);

it("re-classifies a renamed decided account and replaces a renamed pending offer", async () => {
    const { registry, store } = setup({
        accounts: [{ id: "x", name: "New Loan", offbudget: true }],
        balances: { x: -1000 },
    });
    await registry._computeSyncAll();
    expect(store.decisionFor("x", "New Loan")?.loan).toBe(true);
    stubFetch({ accounts: [{ id: "x", name: "GXS Invest", offbudget: true }], balances: { x: -1000 } });
    await registry._computeSyncAll();
    expect(store.decisionFor("x", "GXS Invest")?.loan).toBe(false);

    const p = setup({ accounts: [{ id: "y", name: "Mystery Pot", offbudget: true }], balances: { y: -100 } });
    await p.registry._computeSyncAll();
    const readPending = () => JSON.parse(readFileSync(p.storePath, "utf8")).pending;
    const firstId = Object.keys(readPending()).find((id) => readPending()[id].accountId === "y");
    expect(firstId).toBeTruthy();
    stubFetch({ accounts: [{ id: "y", name: "Mystery Pot 2", offbudget: true }], balances: { y: -100 } });
    // Mystery Pot 2 still hits the unsure stub profile via /Mystery Pot/.
    await p.registry._computeSyncAll();
    const secondId = Object.keys(readPending()).find((id) => readPending()[id].accountId === "y");
    expect(secondId).not.toBe(firstId);
    expect(readPending()[firstId]).toBeUndefined();
}, 20000);

it("fails the loan leg before touching the store when a balance read fails", async () => {
    const { registry, storePath } = setup({
        accounts: ACCOUNTS,
        balances: BALANCES,
        failBalanceFor: "newloan",
    });
    writeFileSync(storePath, '{"version":1,"decisions":{},"pending":{}}');
    const before = readFileSync(storePath, "utf8");
    const result = await registry._computeSyncAll();
    expect(loanTarget(result)).toMatchObject({ status: "error", delta: 0 });
    expect(readFileSync(storePath, "utf8")).toBe(before);
    expect(jevCalls).toBe(0);
    expect(sentOffers).toHaveLength(0);
}, 20000);

it("fails closed on a corrupt decisions file without overwriting it", async () => {
    const { registry, storePath } = setup({ accounts: ACCOUNTS, balances: BALANCES });
    writeFileSync(storePath, "not json at all");
    const result = await registry._computeSyncAll();
    expect(loanTarget(result)).toMatchObject({ status: "error", delta: 0 });
    expect(readFileSync(storePath, "utf8")).toBe("not json at all");
}, 20000);

it("classifyLoanAccount gates on confidence, margin and evidence", async () => {
    const cfg = { apiKey: "k" };
    const okFetch = async (url, opts) => {
        const body = JSON.parse(opts.body);
        const answers = {};
        for (const [k, q] of Object.entries(body.questions)) {
            answers[k] = q.type === "choice"
                ? { choice: "LOAN", confidence: 0.95, probabilities: { LOAN: 0.95, "NOT A LOAN": 0.04, "NONE OF THESE": 0.01 } }
                : { noul: 0.9 };
        }
        return { ok: true, json: async () => ({ answers }) };
    };
    const r = await classifyLoanAccount({ name: "New Loan", negative: true }, { ...cfg, fetchImpl: okFetch });
    expect(r).toMatchObject({ loan: true, suggestion: "loan" });
    const weakFetch = async () => ({ ok: true, json: async () => ({ answers: { kind: { choice: "LOAN", confidence: 0.4, probabilities: { LOAN: 0.4 } } } }) });
    const w = await classifyLoanAccount({ name: "New Loan", negative: true }, { ...cfg, fetchImpl: weakFetch });
    expect(w.loan).toBeNull();
    const none = await classifyLoanAccount({ name: "New Loan", negative: true }, { ...cfg, fetchImpl: async () => { throw new Error("down"); } });
    expect(none.loan).toBeNull();
    const disabled = await classifyLoanAccount({ name: "New Loan", negative: true }, { fetchImpl: okFetch });
    expect(disabled.loan).toBeNull();
});

it("pins the loan-answer signature vector shared with the Python plugin", () => {
    // HMAC key = hex HMAC-SHA256("test-token", "loan-command"); message "loan:ABC12345".
    expect(signLoanAnswer("loan", "abc12345", "test-token")).toBe(
        "b8c7e3e4d8976c97c688b3851d4ed7ce0f287169ddbdd8bf652226aaee1f7e57",
    );
});

it("answers /loan/answer: persists user decision, 403 bad signature, 404 expired", async () => {
    const dir = mkdtempSync(join(tmpdir(), "loan-answer-482-"));
    dirs.push(dir);
    const store = new LoanAccountStore(join(dir, "decisions.json"));
    const { offer } = store.offerFor("newloan", "New Loan", "loan");
    const handler = createLoanAnswerHandler({ store, token: "test-token" });
    const call = (body, sig) => new Promise((resolve) => {
        const req = { body, get: (h) => (h === "X-Loan-Signature" ? sig : undefined) };
        const res = {
            statusCode: 200,
            status(c) { this.statusCode = c; return this; },
            json(o) { resolve({ status: this.statusCode, body: o }); return this; },
        };
        handler(req, res);
    });
    const good = await call({ id: offer.id, action: "loan" }, signLoanAnswer("loan", offer.id, "test-token"));
    expect(good).toMatchObject({ status: 200, body: { ok: true, result: "loan" } });
    expect(store.decisionFor("newloan", "New Loan")).toMatchObject({ loan: true, source: "user" });
    expect(JSON.parse(readFileSync(join(dir, "decisions.json"), "utf8")).pending[offer.id]).toBeUndefined();
    const bad = await call({ id: offer.id, action: "loan" }, "deadbeef");
    expect(bad.status).toBe(403);
    const expired = await call({ id: "ZZZZ9999", action: "notloan" }, signLoanAnswer("notloan", "ZZZZ9999", "test-token"));
    expect(expired).toMatchObject({ status: 404, body: { ok: false, reason: "expired" } });
});

it("formatSyncResult keeps pending names ahead of analysis body", () => {
    const out = formatSyncResult({
        sync_targets: [
            { name: "Loan balance", status: "updated", delta: -1, pending_accounts: ["New Loan"] },
        ],
        analysis: { message_body: "ANALYSIS BODY" },
    });
    expect(out).toContain("New Loan");
    expect(out).toContain("ANALYSIS BODY");
    expect(out.indexOf("New Loan")).toBeLessThan(out.indexOf("ANALYSIS BODY"));
});

it("portfolio-sync.sh PARSE_PROG prints pending account names", () => {
    const scriptPath = join(process.cwd(), "..", "hermes", "scripts", "portfolio-sync.sh");
    const script = readFileSync(scriptPath, "utf8");
    const m = script.match(/PARSE_PROG <<'PARSE_EOF' \|\| true\n([\s\S]*?)\nPARSE_EOF/);
    expect(m).toBeTruthy();
    const fixture = JSON.stringify({
        sync_targets: [
            { name: "Loan balance", status: "updated", delta: -1, pending_accounts: ["New Loan"] },
        ],
    });
    const out = execFileSync("python3", ["-c", m[1]], { input: fixture, encoding: "utf8" });
    expect(out).toContain("New Loan");
});

it("loan-jev-482.empty-candidates: empty candidate set fails the leg, never zeroes PP loan", async () => {
    const { registry } = setup({ accounts: [], balances: {} });
    const result = await registry._computeSyncAll();
    expect(loanTarget(result)).toMatchObject({ status: "error", delta: 0 });
    expect(loanTarget(result).amount).toBeUndefined();
}, 20000);

it("loan-jev-482.malformed-notify-url: bad NOTIFY_URL degrades to pending, leg still syncs", async () => {
    const { registry } = setup({
        accounts: [{ id: "mystery", name: "Mystery Pot", offbudget: true }],
        balances: { mystery: -5000 },
    });
    registry._config.notifyUrl = "hermes:8644/webhooks/notify"; // no scheme
    const result = await registry._computeSyncAll();
    expect(loanTarget(result).status).not.toBe("error");
    expect(loanTarget(result).pending_accounts).toEqual(["Mystery Pot"]);
}, 20000);

it("loan-jev-482.newline-name: offer text stays single-line for the Dots card", async () => {
    let body = null;
    const fetchImpl = async (_url, opts) => { body = opts.body; return { ok: true }; };
    const ok = await sendLoanOffer({
        url: "http://hermes.test/webhooks/learning-offer",
        secret: "s",
        offer: { id: "ABC12345", name: 'New\nLoan "x"', suggestion: "loan" },
        fetchImpl,
    });
    expect(ok).toBe(true);
    const message = JSON.parse(body).message;
    expect(message.split("\n")).toHaveLength(1);
    expect(message).toMatch(/Tap \/loan_abc12345 or \/notloan_abc12345/);
});
