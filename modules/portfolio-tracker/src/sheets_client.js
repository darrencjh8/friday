/**
 * Writes the portfolio taxonomy to a spreadsheet through the MCP server that
 * Google runs for Sheets, with the service account. The terms at
 * https://workspace.google.com/terms/ai-tools are why this is not a REST call.
 */

import { google } from 'googleapis';

// The endpoint for clients that cannot show Google's approval prompts.
const URL = 'https://sheetsmcp.googleapis.com/mcp/v1self';
const PROTOCOL = '2026-07-28';

export class SheetsClient {
  constructor(serviceAccountJson, sheetId) {
    this._auth = new google.auth.GoogleAuth({
      credentials: JSON.parse(serviceAccountJson),
      scopes: ['https://www.googleapis.com/auth/spreadsheets'],
    });
    this._sheetId = sheetId;
  }

  async writeRange(range, values) {
    await this._call('update_values', { spreadsheetId: this._sheetId, range, values });
  }

  async _call(tool, args) {
    const res = await fetch(URL, {
      method: 'POST',
      signal: AbortSignal.timeout(60_000),
      headers: {
        Authorization: `Bearer ${await this._auth.getAccessToken()}`,
        'Content-Type': 'application/json',
        Accept: 'application/json, text/event-stream',
        'MCP-Protocol-Version': PROTOCOL,
        'Mcp-Method': 'tools/call',
        'Mcp-Name': tool,
      },
      body: JSON.stringify({
        jsonrpc: '2.0',
        id: 1,
        method: 'tools/call',
        params: {
          name: tool,
          arguments: args,
          _meta: {
            'io.modelcontextprotocol/protocolVersion': PROTOCOL,
            'io.modelcontextprotocol/clientInfo': { name: 'portfolio-tracker', version: '1' },
            'io.modelcontextprotocol/clientCapabilities': {},
          },
        },
      }),
    });
    const text = await res.text();
    let reply = {};
    try {
      // The reply is JSON, or an event stream whose last data line is the JSON.
      const data = text.split('\n').filter((line) => line.startsWith('data:')).pop();
      reply = JSON.parse(data ? data.slice(5) : text);
    } catch {
      // Not JSON: reported below as a failure.
    }
    const { result, error } = reply;
    if (!res.ok || error || !result || result.isError || result.resultType === 'input_required') {
      const detail = error?.message || result?.content?.map((c) => c.text).join(' ') || 'no detail';
      throw new Error(`sheets ${tool} failed (HTTP ${res.status}): ${detail.slice(0, 300)}`);
    }
    return result;
  }
}
