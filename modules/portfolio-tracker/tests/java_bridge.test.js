/**
 * Java CLI bridge tests — PpJavaBridge.
 */
import { describe, it, expect, beforeEach, vi } from "vitest";
import { EventEmitter } from "events";

const {
    mockExistsSync,
    mockReadFileSync,
    mockPullFromOneDrive,
    mockPushToOneDrive,
    mockSpawn,
} = vi.hoisted(() => ({
    mockExistsSync: vi.fn(),
    mockReadFileSync: vi.fn(),
    mockPullFromOneDrive: vi.fn(),
    mockPushToOneDrive: vi.fn(),
    mockSpawn: vi.fn(),
}));

vi.mock("fs", () => ({
    existsSync: mockExistsSync,
    readFileSync: mockReadFileSync,
}));

vi.mock("child_process", () => ({
    spawn: mockSpawn,
}));

vi.mock("../src/onedrive.js", () => ({
    pullFromOneDrive: mockPullFromOneDrive,
    pushToOneDrive: mockPushToOneDrive,
}));

/**
 * Build a mock child process that emits events asynchronously.
 */
function createMockProcess({
    stdoutData,
    stderrData,
    exitCode = 0,
    error = null,
} = {}) {
    const stdout = new EventEmitter();
    const stderr = new EventEmitter();
    const proc = new EventEmitter();
    proc.stdout = stdout;
    proc.stderr = stderr;

    setImmediate(() => {
        if (error) {
            proc.emit("error", error);
            return;
        }
        if (stdoutData !== undefined) {
            const data =
                typeof stdoutData === "string"
                    ? stdoutData
                    : JSON.stringify(stdoutData);
            stdout.emit("data", data);
        }
        if (stderrData !== undefined) {
            const data =
                typeof stderrData === "string"
                    ? stderrData
                    : JSON.stringify(stderrData);
            stderr.emit("data", data);
        }
        proc.emit("close", exitCode);
    });

    return proc;
}

import { PpJavaBridge } from "../src/java_bridge.js";

describe("PpJavaBridge", () => {
    const jarPath = "/app/pp-cli.jar";
    const xmlPath = "/data/portfolio.xml";

    beforeEach(() => {
        vi.clearAllMocks();
        mockExistsSync.mockReturnValue(true);
        mockPullFromOneDrive.mockResolvedValue({ success: true });
    });

    describe("constructor", () => {
        it("sets jarPath, xmlPath, password, and timeout", () => {
            const bridge = new PpJavaBridge(jarPath, xmlPath, "secret", 60);
            expect(bridge._jarPath).toBe(jarPath);
            expect(bridge._xmlPath).toBe(xmlPath);
            expect(bridge._password).toBe("secret");
            expect(bridge._timeout).toBe(60000);
        });

        it("defaults password to empty string and timeout to 30s", () => {
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            expect(bridge._password).toBe("");
            expect(bridge._timeout).toBe(30000);
        });
    });

    describe("_validateJar", () => {
        it("does not throw when JAR exists", () => {
            mockExistsSync.mockReturnValue(true);
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            expect(() => bridge._validateJar()).not.toThrow();
        });

        it("throws when JAR is missing", () => {
            mockExistsSync.mockReturnValue(false);
            const bridge = new PpJavaBridge("/missing/cli.jar", xmlPath);
            expect(() => bridge._validateJar()).toThrow(
                "Java CLI JAR not found",
            );
        });
    });

    describe("_runCommand", () => {
        let bridge;

        beforeEach(() => {
            vi.clearAllMocks();
            mockExistsSync.mockReturnValue(true);
            bridge = new PpJavaBridge(jarPath, xmlPath);
        });

        it("spawns Java with correct args", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { accounts: [] } }),
            );
            await bridge._runCommand("accounts", "--file", xmlPath);
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                ["-jar", jarPath, "accounts", "--file", xmlPath],
                expect.objectContaining({ stdio: ["ignore", "pipe", "pipe"] }),
            );
        });

        it("includes --password flag when password is set", async () => {
            const pwBridge = new PpJavaBridge(jarPath, xmlPath, "mypass");
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: {} }));
            await pwBridge._runCommand("status", "--file", xmlPath);
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                [
                    "-jar",
                    jarPath,
                    "status",
                    "--password",
                    "mypass",
                    "--file",
                    xmlPath,
                ],
                expect.any(Object),
            );
        });

        it("returns parsed JSON from stdout", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stdoutData: { summary: { total_value_native: "50000.00" } },
                }),
            );
            const result = await bridge._runCommand(
                "status",
                "--file",
                xmlPath,
            );
            expect(result).toEqual({
                summary: { total_value_native: "50000.00" },
            });
        });

        it("returns raw object when stdout is not valid JSON", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: "plain text output" }),
            );
            const result = await bridge._runCommand(
                "status",
                "--file",
                xmlPath,
            );
            expect(result).toEqual({ raw: "plain text output" });
        });

        it("rejects with error when Java is not installed", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ error: new Error("spawn java ENOENT") }),
            );
            await expect(
                bridge._runCommand("accounts", "--file", xmlPath),
            ).rejects.toThrow("Java not found");
        });

        it("rejects with error on non-zero exit code", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stderrData: "Something went wrong",
                    exitCode: 1,
                }),
            );
            await expect(
                bridge._runCommand("accounts", "--file", xmlPath),
            ).rejects.toThrow("Java CLI error (exit 1)");
        });

        it("reports unknown error when stderr is empty on non-zero exit", async () => {
            mockSpawn.mockReturnValue(createMockProcess({ exitCode: 2 }));
            await expect(
                bridge._runCommand("accounts", "--file", xmlPath),
            ).rejects.toThrow("unknown error");
        });

        it("parses JSON error from stderr", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stderrData: { error: "Account not found" },
                    exitCode: 1,
                }),
            );
            await expect(
                bridge._runCommand("accounts", "--file", xmlPath),
            ).rejects.toThrow("Account not found");
        });

        it("auto-recovers from corruption by re-downloading and retrying", async () => {
            mockPullFromOneDrive.mockResolvedValue({ success: true });
            mockSpawn
                .mockReturnValueOnce(
                    createMockProcess({
                        stderrData: "File is corrupt - IllegalBlockSize",
                        exitCode: 1,
                    }),
                )
                .mockReturnValueOnce(
                    createMockProcess({
                        stdoutData: { accounts: [{ id: "acct-1" }] },
                    }),
                );
            const result = await bridge._runCommand(
                "accounts",
                "--file",
                xmlPath,
            );
            expect(result).toEqual({ accounts: [{ id: "acct-1" }] });
            expect(mockPullFromOneDrive).toHaveBeenCalled();
            expect(mockSpawn).toHaveBeenCalledTimes(2);
        });

        it("rejects when corruption recovery pull fails", async () => {
            mockPullFromOneDrive.mockRejectedValue(new Error("OneDrive down"));
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stderrData: "decrypt error: IllegalBlockSize",
                    exitCode: 1,
                }),
            );
            await expect(
                bridge._runCommand("accounts", "--file", xmlPath),
            ).rejects.toThrow("Java CLI error (exit 1)");
        });

        it("validates JAR before spawning", async () => {
            mockExistsSync.mockReturnValue(false);
            const badBridge = new PpJavaBridge("/missing/cli.jar", xmlPath);
            await expect(
                badBridge._runCommand("accounts", "--file", xmlPath),
            ).rejects.toThrow("Java CLI JAR not found");
        });

        it("passes additional args after command name", async () => {
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: {} }));
            await bridge._runCommand(
                "query",
                "--file",
                xmlPath,
                "--search",
                "AAPL",
            );
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                [
                    "-jar",
                    jarPath,
                    "query",
                    "--file",
                    xmlPath,
                    "--search",
                    "AAPL",
                ],
                expect.any(Object),
            );
        });
    });

    describe("getAccounts", () => {
        it("returns array when result is an array", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stdoutData: [{ id: "acct-1", name: "IBKR USD" }],
                }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.getAccounts();
            expect(result).toEqual([{ id: "acct-1", name: "IBKR USD" }]);
        });

        it("extracts accounts property from object result", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stdoutData: { accounts: [{ id: "acct-1" }] },
                }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.getAccounts();
            expect(result).toEqual([{ id: "acct-1" }]);
        });

        it("returns empty array when no accounts", async () => {
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: {} }));
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.getAccounts();
            expect(result).toEqual([]);
        });
    });

    describe("getStatus", () => {
        it("returns status from Java CLI", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stdoutData: { summary: { total_value_native: "12345.67" } },
                }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.getStatus();
            expect(result).toEqual({
                summary: { total_value_native: "12345.67" },
            });
        });

        it("passes --history-months only when asked", async () => {
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: {} }));
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.getStatus();
            expect(mockSpawn.mock.calls.at(-1)[1]).not.toContain(
                "--history-months",
            );
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: {} }));
            await bridge.getStatus(24);
            const args = mockSpawn.mock.calls.at(-1)[1];
            expect(args).toContain("--history-months");
            expect(args[args.indexOf("--history-months") + 1]).toBe("24");
        });
    });

    describe("pull", () => {
        it("returns ok status when pull succeeds", async () => {
            mockPullFromOneDrive.mockResolvedValue({ success: true });
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.pull();
            expect(result).toEqual({ status: "ok", detail: "downloaded" });
        });

        it("returns error status when pull returns error info", async () => {
            mockPullFromOneDrive.mockResolvedValue({
                success: false,
                error: "Network error",
            });
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.pull();
            expect(result).toEqual({ status: "error", detail: "Network error" });
        });

        it("returns error when pullFromOneDrive throws", async () => {
            mockPullFromOneDrive.mockRejectedValue(new Error("crash"));
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.pull();
            expect(result).toEqual({ status: "error", detail: "crash" });
        });

        const balanceArgs = {
            accountId: "acct-1",
            amount: 100,
            currencyCode: "SGD",
            date: "2026-12-09",
        };
        const okBalance = () =>
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "updated" } }),
            );
        const pendingProc = () => {
            const proc = new EventEmitter();
            proc.stdout = new EventEmitter();
            proc.stderr = new EventEmitter();
            return proc;
        };

        it("skips pull while local writes are unpushed", async () => {
            okBalance();
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.updateBalance(balanceArgs);
            mockPullFromOneDrive.mockClear();
            const result = await bridge.pull();
            expect(result).toEqual({
                status: "skipped",
                detail: "local-dirty",
            });
            expect(mockPullFromOneDrive).not.toHaveBeenCalled();
        });

        it("a cash deletion blocks the pull, a refused one does not", async () => {
            const args = { transactionId: "t1", expectedDate: "2026-06-17", expectedAmount: 0.03 };
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            mockPullFromOneDrive.mockResolvedValue({ success: true });
            mockPushToOneDrive.mockResolvedValue({ success: true });
            await bridge.push(); // clears what an earlier test left unpushed
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: { status: "refused" } }));
            await bridge.deleteCashItem(args);
            expect((await bridge.pull()).status).toBe("ok");
            mockSpawn.mockReturnValue(createMockProcess({ stdoutData: { status: "deleted" } }));
            await bridge.deleteCashItem(args);
            expect((await bridge.pull()).status).toBe("skipped");
        });

        it("in-flight mutation blocks pull until write completes", async () => {
            const proc = pendingProc();
            mockSpawn.mockReturnValue(proc);
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const write = bridge.updateBalance(balanceArgs);
            await new Promise((r) => setImmediate(r));
            const pullPromise = bridge.pull();
            await new Promise((r) => setTimeout(r, 30));
            expect(mockPullFromOneDrive).not.toHaveBeenCalled();
            proc.stdout.emit("data", JSON.stringify({ status: "updated" }));
            proc.emit("close", 0);
            await write;
            const result = await pullPromise;
            expect(result.status).toBe("skipped");
            expect(mockPullFromOneDrive).not.toHaveBeenCalled();
        });

        it("getStatus waits for in-flight mutation", async () => {
            const proc = pendingProc();
            mockSpawn
                .mockReturnValueOnce(proc)
                .mockImplementation(() =>
                    createMockProcess({
                        stdoutData: { summary: { total_value_native: "1" } },
                    }),
                );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const write = bridge.updateBalance(balanceArgs);
            await new Promise((r) => setImmediate(r));
            const statusPromise = bridge.getStatus();
            await new Promise((r) => setTimeout(r, 30));
            expect(mockSpawn).toHaveBeenCalledTimes(1);
            proc.stdout.emit("data", JSON.stringify({ status: "updated" }));
            proc.emit("close", 0);
            await write;
            await statusPromise;
            expect(mockSpawn).toHaveBeenCalledTimes(2);
        });

        it("pulls again after push clears dirty", async () => {
            okBalance();
            mockPushToOneDrive.mockResolvedValue({ success: true });
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.updateBalance(balanceArgs);
            await bridge.push();
            mockPullFromOneDrive.mockClear();
            const result = await bridge.pull();
            expect(result).toEqual({ status: "ok", detail: "downloaded" });
            expect(mockPullFromOneDrive).toHaveBeenCalledTimes(1);
        });

        it("skipped pull does not clear dirty", async () => {
            okBalance();
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.updateBalance(balanceArgs);
            expect((await bridge.pull()).status).toBe("skipped");
            expect((await bridge.pull()).status).toBe("skipped");
            expect(mockPullFromOneDrive).not.toHaveBeenCalled();
        });

        it("failed push keeps dirty", async () => {
            okBalance();
            mockPushToOneDrive.mockResolvedValue({
                success: false,
                error: "Upload rejected",
            });
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.updateBalance(balanceArgs);
            expect((await bridge.push()).status).toBe("error");
            mockPullFromOneDrive.mockClear();
            expect((await bridge.pull()).status).toBe("skipped");
            expect(mockPullFromOneDrive).not.toHaveBeenCalled();
        });

        it("rejected mutation still marks dirty", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ exitCode: 1, stderrData: "boom" }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await expect(
                bridge.updateBalance(balanceArgs),
            ).rejects.toThrow();
            mockPullFromOneDrive.mockClear();
            expect((await bridge.pull()).status).toBe("skipped");
            expect(mockPullFromOneDrive).not.toHaveBeenCalled();
        });

        it("corruption-retry mutation marks dirty", async () => {
            mockSpawn
                .mockReturnValueOnce(
                    createMockProcess({
                        exitCode: 1,
                        stderrData: "IllegalBlockSizeException corrupt",
                    }),
                )
                .mockImplementation(() =>
                    createMockProcess({
                        stdoutData: { status: "inserted" },
                    }),
                );
            mockPullFromOneDrive.mockResolvedValue({ success: true });
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.insertTransaction({
                accountId: "acct-1",
                txnType: "Buy",
                date: "2026-12-09",
                shares: 1,
                price: 10,
                currencyCode: "USD",
            });
            expect(mockPullFromOneDrive).toHaveBeenCalledTimes(1);
            expect((await bridge.pull()).status).toBe("skipped");
            expect(mockPullFromOneDrive).toHaveBeenCalledTimes(1);
        });
    });

    describe("push", () => {
        it("returns ok status when push succeeds", async () => {
            mockPushToOneDrive.mockResolvedValue({ success: true });
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.push();
            expect(result).toEqual({ status: "ok", detail: "uploaded" });
        });

        it("returns error when pushToOneDrive throws", async () => {
            mockPushToOneDrive.mockRejectedValue(new Error("Upload failed"));
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.push();
            expect(result).toEqual({
                status: "error",
                detail: "Upload failed",
            });
        });
    });

    describe("querySecurity", () => {
        it("queries by search term", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({
                    stdoutData: { ticker: "AAPL", shares: 100, price: 185.3 },
                }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.querySecurity("AAPL");
            expect(result).toEqual({
                ticker: "AAPL",
                shares: 100,
                price: 185.3,
            });
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                expect.arrayContaining([
                    "query",
                    "--file",
                    xmlPath,
                    "--search",
                    "AAPL",
                ]),
                expect.any(Object),
            );
        });
    });

    describe("insertTransaction", () => {
        it("inserts a transaction with all fields", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "inserted" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.insertTransaction({
                accountId: "acct-1",
                securityId: "sec-aapl",
                txnType: "Buy",
                date: "2026-06-01",
                shares: 100,
                price: 185.3,
                currencyCode: "USD",
                fees: 1.5,
                taxes: 0.75,
                notes: "Test trade",
            });
            expect(result).toEqual({ status: "inserted" });
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                expect.arrayContaining([
                    "insert",
                    "--account-id",
                    "acct-1",
                    "--security-id",
                    "sec-aapl",
                    "--type",
                    "Buy",
                    "--date",
                    "2026-06-01",
                    "--shares",
                    "100",
                    "--price",
                    "185.3",
                    "--currency",
                    "USD",
                    "--fees",
                    "1.5",
                    "--taxes",
                    "0.75",
                    "--notes",
                    "Test trade",
                ]),
                expect.any(Object),
            );
        });

        it("omits security-id and notes when not provided", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "inserted" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.insertTransaction({
                accountId: "acct-1",
                txnType: "Deposit",
                date: "2026-06-01",
                shares: 5000,
                price: 1,
                currencyCode: "SGD",
            });
            const callArgs = mockSpawn.mock.calls[0][1];
            expect(callArgs).not.toContain("--security-id");
            expect(callArgs).not.toContain("--notes");
        });

        it("defaults fees and taxes to 0", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "inserted" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.insertTransaction({
                accountId: "acct-1",
                txnType: "Buy",
                date: "2026-06-01",
                shares: 10,
                price: 100,
                currencyCode: "USD",
            });
            const callArgs = mockSpawn.mock.calls[0][1];
            const feesIdx = callArgs.indexOf("--fees");
            const taxesIdx = callArgs.indexOf("--taxes");
            expect(callArgs[feesIdx + 1]).toBe("0");
            expect(callArgs[taxesIdx + 1]).toBe("0");
        });

        it("forwards a zero-cost DeliveryInbound with portfolio-id", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "inserted" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.insertTransaction({
                accountId: "acct-1",
                securityId: "sec-aapl",
                txnType: "DeliveryInbound",
                date: "2026-06-01",
                shares: 0.12345678,
                price: 0,
                currencyCode: "SGD",
                portfolioId: "portfolio-uuid-1",
            });
            expect(result).toEqual({ status: "inserted" });
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                expect.arrayContaining([
                    "insert",
                    "--type",
                    "DeliveryInbound",
                    "--shares",
                    "0.12345678",
                    "--price",
                    "0",
                    "--portfolio-id",
                    "portfolio-uuid-1",
                ]),
                expect.any(Object),
            );
        });

        it("forwards --provisional when true and omits it when false", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "inserted" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.insertTransaction({
                accountId: "acct-1",
                securityId: "sec-aapl",
                txnType: "DeliveryInbound",
                date: "2026-06-01",
                shares: 0.12345678,
                price: 0,
                currencyCode: "SGD",
                portfolioId: "portfolio-uuid-1",
                provisional: true,
            });
            expect(mockSpawn.mock.calls[0][1]).toContain("--provisional");

            mockSpawn.mockClear();
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "inserted" } }),
            );
            await bridge.insertTransaction({
                accountId: "acct-1",
                securityId: "sec-aapl",
                txnType: "DeliveryInbound",
                date: "2026-06-01",
                shares: 0.12345678,
                price: 0,
                currencyCode: "SGD",
                portfolioId: "portfolio-uuid-1",
                provisional: false,
            });
            expect(mockSpawn.mock.calls[0][1]).not.toContain("--provisional");
        });
    });

    describe("updateDelivery / reverseDelivery", () => {
        it("updateDelivery forwards update-delivery with all flags", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "updated" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.updateDelivery({
                transactionId: "txn-uuid-1",
                expectedSecurityId: "sec-aapl",
                expectedShares: 10,
                shares: 0.5,
                price: 2.5,
                fees: 1,
                taxes: 0.5,
                notes: "broker confirmed",
                confirm: true,
            });
            expect(result).toEqual({ status: "updated" });
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                expect.arrayContaining([
                    "update-delivery",
                    "--transaction-id",
                    "txn-uuid-1",
                    "--expected-security-id",
                    "sec-aapl",
                    "--expected-shares",
                    "10",
                    "--shares",
                    "0.5",
                    "--price",
                    "2.5",
                    "--fees",
                    "1",
                    "--taxes",
                    "0.5",
                    "--notes",
                    "broker confirmed",
                    "--confirm",
                ]),
                expect.any(Object),
            );
        });

        it("updateDelivery defaults fees/taxes to 0 and omits optional flags", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "updated" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.updateDelivery({
                transactionId: "txn-uuid-1",
                expectedSecurityId: "sec-aapl",
                shares: 0.5,
                price: 2.5,
            });
            const callArgs = mockSpawn.mock.calls[0][1];
            const feesIdx = callArgs.indexOf("--fees");
            const taxesIdx = callArgs.indexOf("--taxes");
            expect(callArgs[feesIdx + 1]).toBe("0");
            expect(callArgs[taxesIdx + 1]).toBe("0");
            expect(callArgs).not.toContain("--expected-shares");
            expect(callArgs).not.toContain("--notes");
            expect(callArgs).not.toContain("--confirm");
        });

        it("reverseDelivery forwards reverse-delivery", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "reversed" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            const result = await bridge.reverseDelivery({
                transactionId: "txn-uuid-1",
                expectedSecurityId: "sec-aapl",
                notes: "wrong portfolio",
            });
            expect(result).toEqual({ status: "reversed" });
            expect(mockSpawn).toHaveBeenCalledWith(
                "java",
                expect.arrayContaining([
                    "reverse-delivery",
                    "--transaction-id",
                    "txn-uuid-1",
                    "--expected-security-id",
                    "sec-aapl",
                    "--notes",
                    "wrong portfolio",
                ]),
                expect.any(Object),
            );
        });

        it("reverseDelivery omits optional flags when absent", async () => {
            mockSpawn.mockReturnValue(
                createMockProcess({ stdoutData: { status: "reversed" } }),
            );
            const bridge = new PpJavaBridge(jarPath, xmlPath);
            await bridge.reverseDelivery({
                transactionId: "txn-uuid-1",
                expectedSecurityId: "sec-aapl",
            });
            const callArgs = mockSpawn.mock.calls[0][1];
            expect(callArgs).not.toContain("--expected-shares");
            expect(callArgs).not.toContain("--notes");
        });
    });
});
