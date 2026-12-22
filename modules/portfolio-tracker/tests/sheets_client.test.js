/**
 * Sheets client tests.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

vi.mock("googleapis", () => ({
  google: {
    auth: {
      GoogleAuth: vi.fn().mockImplementation(function () {
        return { getAccessToken: async () => "sa-token" };
      }),
    },
  },
}));

import { SheetsClient } from "../src/sheets_client.js";

const serviceAccount = JSON.stringify({ client_email: "test@example.com", private_key: "test-key" });
const reply = (body, status = 200) =>
  new Response(typeof body === "string" ? body : JSON.stringify(body), { status });
const ok = { jsonrpc: "2.0", id: 1, result: { structuredContent: { content: { updatedCells: 1 } } } };

describe("SheetsClient", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("throws SyntaxError on an invalid service account", () => {
    expect(() => new SheetsClient("not-valid-json", "sheet-123")).toThrow(SyntaxError);
  });

  it("writes values through the update_values tool", async () => {
    fetchMock.mockResolvedValue(reply(ok));
    await new SheetsClient(serviceAccount, "sheet-123").writeRange("Sheet1!A1", [[12.5]]);
    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe("https://sheetsmcp.googleapis.com/mcp/v1self");
    expect(options.headers.Authorization).toBe("Bearer sa-token");
    expect(options.headers["Mcp-Name"]).toBe("update_values");
    expect(JSON.parse(options.body).params).toMatchObject({
      name: "update_values",
      arguments: { spreadsheetId: "sheet-123", range: "Sheet1!A1", values: [[12.5]] },
    });
  });

  it("reads an event-stream reply", async () => {
    fetchMock.mockResolvedValue(reply(`event: message\ndata: ${JSON.stringify(ok)}\n\n`));
    await expect(new SheetsClient(serviceAccount, "s").writeRange("A1", [[1]])).resolves.toBeUndefined();
  });

  it.each([
    ["an HTTP error", { error: { message: "API is disabled" } }, 403, "API is disabled"],
    ["a tool error", { result: { isError: true, content: [{ text: "Write denied" }] } }, 200, "Write denied"],
    ["an approval request", { result: { resultType: "input_required" } }, 200, "update_values failed"],
    ["a reply that is not JSON", "<html>", 200, "update_values failed"],
  ])("throws on %s", async (_name, body, status, message) => {
    fetchMock.mockResolvedValue(reply(body, status));
    await expect(new SheetsClient(serviceAccount, "s").writeRange("A1", [[1]])).rejects.toThrow(message);
  });
});
