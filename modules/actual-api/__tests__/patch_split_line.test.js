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
    updateTransaction: jest.fn(),
}));

require("../server");
const actual = require("@actual-app/api");

const patch = () =>
    mockApp.patch.mock.calls.find(([p]) => p === "/transactions/:id")[1];

function mockRes() {
    return {
        json: jest.fn().mockReturnThis(),
        status: jest.fn().mockReturnThis(),
    };
}

// getTransactions nests split lines under their parent, the shape
// @actual-app/api returns.
const ROWS = [
    { id: "plain", amount: -500 },
    {
        id: "parent",
        is_parent: true,
        amount: -300,
        subtransactions: [
            { id: "line-1", is_child: true, parent_id: "parent", amount: -100 },
            { id: "line-2", is_child: true, parent_id: "parent", amount: -200 },
        ],
    },
];

beforeEach(() => {
    actual.init.mockReset().mockResolvedValue(undefined);
    actual.getBudgets
        .mockReset()
        .mockResolvedValue([{ name: "test-budget", groupId: "g1" }]);
    actual.downloadBudget.mockReset().mockResolvedValue(undefined);
    actual.getAccounts.mockReset().mockResolvedValue([]);
    actual.getTransactions.mockReset().mockResolvedValue(ROWS);
    actual.updateTransaction.mockReset().mockResolvedValue(undefined);
});

test("refuses to edit a line inside a split and writes nothing", async () => {
    const res = mockRes();
    await patch()({ params: { id: "line-2" }, query: {}, body: { notes: "x" } }, res);
    expect(res.status).toHaveBeenCalledWith(409);
    expect(res.json).toHaveBeenCalledWith({
        error: expect.stringMatching(/split/i),
    });
    expect(actual.updateTransaction).not.toHaveBeenCalled();
});

test("still edits a split's parent", async () => {
    const res = mockRes();
    await patch()({ params: { id: "parent" }, query: {}, body: { notes: "x" } }, res);
    expect(actual.updateTransaction).toHaveBeenCalledWith("parent", { notes: "x" });
    expect(res.status).not.toHaveBeenCalled();
});

test("still edits a plain transaction", async () => {
    const res = mockRes();
    await patch()({ params: { id: "plain" }, query: {}, body: { category: "c" } }, res);
    expect(actual.updateTransaction).toHaveBeenCalledWith("plain", { category: "c" });
});
