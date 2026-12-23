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
    expect(url).toBe("https://sheetsmcp.googleapis.com/mcp/v1");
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
    ["an approval request it cannot show", { result: { resultType: "input_required" } }, 200, "Google asks for approval"],
    ["a reply that is not JSON", "<html>", 200, "update_values failed"],
  ])("throws on %s", async (_name, body, status, message) => {
    fetchMock.mockResolvedValue(reply(body, status));
    await expect(new SheetsClient(serviceAccount, "s").writeRange("A1", [[1]])).rejects.toThrow(message);
  });

  // The shapes from https://developers.google.com/workspace/guides/mcp-elicitation.
  const question = {
    resultType: "input_required",
    inputRequests: { approval_choice: { method: "elicitation/create", params: {
      mode: "form", message: "Update 2 cells",
      requestedSchema: { type: "object", properties: { approval_choice: {
        type: "string", title: "Allow this?", enum: ["ALLOW_ONCE", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"] } } },
    } } },
    requestState: "opaque",
  };
  const sent = (n) => JSON.parse(fetchMock.mock.calls[n][1].body);

  it("asks for approval, then passes the owner's yes with the same arguments", async () => {
    fetchMock.mockResolvedValueOnce(reply({ result: question })).mockResolvedValueOnce(reply(ok));
    const client = new SheetsClient(serviceAccount, "s");

    const asked = await client.requestWrite("G2:G3", [[1], [2]]);
    expect(asked).toEqual({ question: "Update 2 cells Allow this?", state: "opaque" });
    expect(sent(0).params._meta["io.modelcontextprotocol/clientCapabilities"]).toEqual({ elicitation: { form: {} } });
    expect(sent(0).params).not.toHaveProperty("inputResponses");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await client.confirmWrite("G2:G3", [[1], [2]], asked.state);
    expect(sent(1).id).not.toBe(sent(0).id);
    expect(sent(1).params.arguments).toEqual(sent(0).params.arguments);
    expect(sent(1).params.requestState).toBe("opaque");
    expect(sent(1).params.inputResponses).toEqual({
      approval_choice: { action: "accept", content: { approval_choice: "ALLOW_ONCE" } },
    });
  });

  it("does not answer a second question", async () => {
    fetchMock.mockImplementation(async () => reply({ result: question }));
    await expect(new SheetsClient(serviceAccount, "s").confirmWrite("A1", [[1]], "old")).rejects.toThrow("Google asks for approval");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["Google writes without asking", ok.result, "without asking"],
    ["the form is not an approval", { ...question, inputRequests: { other: {} } }, "something other than an approval"],
  ])("fails when %s", async (_name, result, message) => {
    fetchMock.mockResolvedValue(reply({ result }));
    await expect(new SheetsClient(serviceAccount, "s").requestWrite("A1", [[1]])).rejects.toThrow(message);
  });

  it("reads the numbers of a column", async () => {
    const rowData = [{ values: [{ userEnteredValue: { numberValue: 5 } }] }, {}, { values: [{ userEnteredValue: { stringValue: "x" } }] }];
    fetchMock.mockResolvedValue(reply({ result: { content: [{ type: "text", text: JSON.stringify({ content: { sheets: [{ data: [{ rowData }] }] } }) }] } }));
    await expect(new SheetsClient(serviceAccount, "s").readColumn("G2:G4")).resolves.toEqual([5, undefined, undefined]);
  });
});
