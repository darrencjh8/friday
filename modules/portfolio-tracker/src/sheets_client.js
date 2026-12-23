/**
 * Writes the portfolio taxonomy to a spreadsheet through the MCP server that
 * Google runs for Sheets, with the service account. The terms at
 * https://workspace.google.com/terms/ai-tools are why this is not a REST call.
 */

import { google } from 'googleapis';

const URL = 'https://sheetsmcp.googleapis.com/mcp/v1';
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

  /** The numbers of a one-column range, top to bottom; undefined where a cell holds no number. */
  async readColumn(range) {
    const result = await this._call('get_spreadsheet', {
      spreadsheetId: this._sheetId,
      ranges: [range],
      includeGridData: true,
      fields: ['sheets.data.rowData.values.userEnteredValue'],
    });
    const { content } = JSON.parse(result.content[0].text);
    return (content.sheets[0].data[0].rowData || []).map((row) => row.values?.[0]?.userEnteredValue?.numberValue);
  }

  /** Ask for a write. Google answers with its question for the owner and writes nothing yet. */
  async requestWrite(range, values) {
    const result = await this._call('update_values', { spreadsheetId: this._sheetId, range, values }, { ask: true });
    if (result.resultType !== 'input_required') {
      throw new Error(`${range} was changed without asking for approval`);
    }
    const form = result.inputRequests?.approval_choice?.params;
    const choice = form?.requestedSchema?.properties?.approval_choice;
    if (Object.keys(result.inputRequests || {}).length !== 1 || !choice?.enum?.includes('ALLOW_ONCE') || !result.requestState) {
      throw new Error(`${range}: the question was something other than an approval`);
    }
    return { question: [form.message, choice.title].filter(Boolean).join(' '), state: result.requestState };
  }

  /** Pass on the owner's yes to a question from requestWrite. Call this only for an approval they gave. */
  async confirmWrite(range, values, requestState) {
    await this._call('update_values', { spreadsheetId: this._sheetId, range, values }, {
      requestState,
      inputResponses: { approval_choice: { action: 'accept', content: { approval_choice: 'ALLOW_ONCE' } } },
    });
  }

  /** `approval`: absent when no person can be asked, {ask: true} to ask, or the owner's answer. */
  async _call(tool, args, approval) {
    const { ask, ...answer } = approval || {};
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
        id: answer.requestState ? 2 : 1,
        method: 'tools/call',
        params: {
          name: tool,
          arguments: args,
          ...answer,
          _meta: {
            'io.modelcontextprotocol/protocolVersion': PROTOCOL,
            'io.modelcontextprotocol/clientInfo': { name: 'portfolio-tracker', version: '1' },
            'io.modelcontextprotocol/clientCapabilities': approval ? { elicitation: { form: {} } } : {},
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
    if (!res.ok || error || !result || result.isError || (result.resultType === 'input_required' && !ask)) {
      const detail = error?.message || result?.content?.map((c) => c.text).join(' ')
        || (result?.resultType === 'input_required' ? 'Google asks for approval' : 'no detail');
      throw new Error(`sheets ${tool} failed (HTTP ${res.status}): ${detail.slice(0, 300)}`);
    }
    return result;
  }
}
