jest.mock("fs", () => ({ mkdirSync: jest.fn() }));

const mockApp = {
    get: jest.fn(),
    post: jest.fn(),
    patch: jest.fn(),
    delete: jest.fn(),
    use: jest.fn(),
    listen: jest.fn(),
};
jest.mock("express", () => {
    const expr = () => mockApp;
    expr.json = jest.fn(() => "json-mw");
    return expr;
});

jest.mock("@actual-app/api", () => ({
    init: jest.fn(),
    getBudgets: jest.fn(),
    downloadBudget: jest.fn(),
    getAccounts: jest.fn(),
    getTransactions: jest.fn(),
    addTransactions: jest.fn(),
    setBudgetAmount: jest.fn(),
}));

const { buildTransaction } = require("../server");
const actual = require("@actual-app/api");

function findHandler(method, path) {
    const call = mockApp[method].mock.calls.find(([p]) => p === path);
    return call ? call[1] : null;
}

function mockReq(overrides = {}) {
    return { query: {}, body: null, params: {}, ...overrides };
}

function mockRes() {
    return {
        json: jest.fn().mockReturnThis(),
        status: jest.fn().mockReturnThis(),
    };
}

beforeEach(() => {
    actual.init.mockReset().mockResolvedValue(undefined);
    actual.getBudgets
        .mockReset()
        .mockResolvedValue([{ name: "test-budget", groupId: "g1" }]);
    actual.downloadBudget.mockReset().mockResolvedValue(undefined);
    actual.addTransactions.mockReset().mockResolvedValue("ok");
    actual.getAccounts.mockReset().mockResolvedValue([]);
    actual.getTransactions.mockReset().mockResolvedValue([]);
    actual.setBudgetAmount.mockReset().mockResolvedValue(undefined);
});

describe("buildTransaction subtransactions", () => {
    test("passes split lines through with numeric amounts", () => {
        const txn = buildTransaction({
            account: "acc-1",
            amount: -300,
            subtransactions: [
                { amount: "-100", category: "cat-a", notes: "a" },
                { amount: -200, payee: "transfer-payee" },
            ],
        });
        expect(txn.subtransactions).toEqual([
            { amount: -100, category: "cat-a", notes: "a" },
            { amount: -200, payee: "transfer-payee" },
        ]);
    });

    test("omits subtransactions when none are sent", () => {
        expect(buildTransaction({ account: "a", amount: 1 })).not.toHaveProperty(
            "subtransactions",
        );
    });
});

describe("POST /transactions with subtransactions", () => {
    const body = (subs, amount = -300) => ({
        account: "acc-1",
        date: "2026-11-30",
        amount,
        subtransactions: subs,
    });

    test("inserts a split whose lines sum to the parent", async () => {
        const res = mockRes();
        await findHandler("post", "/transactions")(
            mockReq({
                body: body([
                    { amount: -100, category: "cat-a" },
                    { amount: -200, payee: "transfer-payee" },
                ]),
            }),
            res,
        );
        expect(res.status).not.toHaveBeenCalled();
        expect(actual.addTransactions).toHaveBeenCalledWith(
            "acc-1",
            [
                expect.objectContaining({
                    amount: -300,
                    subtransactions: [
                        { amount: -100, category: "cat-a" },
                        { amount: -200, payee: "transfer-payee" },
                    ],
                }),
            ],
            { runTransfers: true },
        );
    });

    test.each([
        ["lines that do not sum to the parent", [{ amount: -100 }, { amount: -150 }]],
        ["an empty list", []],
        ["a non-integer line amount", [{ amount: -100.5 }, { amount: -199.5 }]],
        ["a missing line amount", [{ category: "x" }, { amount: -300 }]],
        ["a non-array value", "nope"],
    ])("rejects %s with 400 and writes nothing", async (_label, subs) => {
        const res = mockRes();
        await findHandler("post", "/transactions")(
            mockReq({ body: body(subs) }),
            res,
        );
        expect(res.status).toHaveBeenCalledWith(400);
        expect(actual.addTransactions).not.toHaveBeenCalled();
    });
});

describe("POST /budget-amount", () => {
    test("sets the category budget for the month", async () => {
        const res = mockRes();
        await findHandler("post", "/budget-amount")(
            mockReq({
                body: { month: "2026-11", category: "cat-a", amount: -67944 },
            }),
            res,
        );
        expect(actual.setBudgetAmount).toHaveBeenCalledWith(
            "2026-11",
            "cat-a",
            -67944,
        );
        expect(res.json).toHaveBeenCalledWith({
            month: "2026-11",
            category: "cat-a",
            amount: -67944,
        });
    });

    test.each([
        ["a bad month", { month: "2026-13", category: "c", amount: 1 }],
        ["a missing category", { month: "2026-11", amount: 1 }],
        ["a fractional amount", { month: "2026-11", category: "c", amount: 1.5 }],
        ["a missing amount", { month: "2026-11", category: "c" }],
    ])("rejects %s with 400", async (_label, b) => {
        const res = mockRes();
        await findHandler("post", "/budget-amount")(mockReq({ body: b }), res);
        expect(res.status).toHaveBeenCalledWith(400);
        expect(actual.setBudgetAmount).not.toHaveBeenCalled();
    });

    test("answers 400 for an unknown budget", async () => {
        const res = mockRes();
        await findHandler("post", "/budget-amount")(
            mockReq({
                body: {
                    budget_id: "nope",
                    month: "2026-11",
                    category: "c",
                    amount: 1,
                },
            }),
            res,
        );
        expect(res.status).toHaveBeenCalledWith(400);
        expect(actual.setBudgetAmount).not.toHaveBeenCalled();
    });
});
