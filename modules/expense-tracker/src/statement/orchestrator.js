/**
 * StatementProcessor — LLM conversation loop for credit card statement reconciliation.
 * Ported 1:1 from src/statement/orchestrator.py
 *
 * Uses the LLM tool-calling loop for multi-step reconciliation of bank/credit card
 * statements. Always marks the email as read and notifies the user on completion
 * or failure.
 */

import { LLMClient, DeepSeekClient } from "../orchestrator.js";
import { extractEmailContent } from "../extractors.js";
import { logger, redactSensitive } from "../logging.js";
import { STATEMENT_PROMPT } from "./prompts.js";
import { CANONICAL_SUFFIX_RE } from "../suffix-facts.js";

const MAX_TOOL_ITERATIONS = 20;

// Re-export for backward compat with tests that import from here
export { DeepSeekClient };

const PASSWORD_RE = /password\s*(?:is|=|:)\s*(\S+)/i;
const GENERIC_TOKENS = new Set([
  "com",
  "net",
  "org",
  "edu",
  "gov",
  "www",
  "sg",
  "my",
  "co",
  "mail",
  "email",
  "emails",
  "noreply",
  "no",
  "reply",
  "donotreply",
  "alerts",
  "alert",
  "statement",
  "statements",
  "estatement",
  "credit",
  "card",
  "cards",
  "bank",
  "banking",
  "your",
  "monthly",
  "account",
  "the",
  "for",
  "and",
  "of",
  "pdf",
  "notification",
  "notifications",
  "service",
  "services",
  "customer",
  "online",
  "digital",
  "secure",
  "message",
  "info",
  "support",
  "billing",
  "payments",
  "payment",
  "fwd",
  "re",
  "fw",
]);

function headerValue(rawText, name) {
  const headerBlock = rawText
    .split(/\r?\n\r?\n/, 1)[0]
    .replace(/\r?\n[ \t]+/g, " ");
  const m = headerBlock.match(new RegExp(`^${name}:[ \\t]*(.*)$`, "im"));
  return m ? m[1] : "";
}

/**
 * Issuer hint tokens (lowercase) derived from the email's From and Subject
 * headers — the issuer is only known to the pipeline via the raw email.
 */
export function deriveIssuerHints(raw) {
  const text = Buffer.isBuffer(raw) ? raw.toString("utf8") : String(raw || "");
  const source = `${headerValue(text, "From")} ${headerValue(text, "Subject")}`;
  const tokens = new Set();
  for (const t of source.toLowerCase().split(/[^a-z0-9]+/)) {
    if (t.length >= 3 && !GENERIC_TOKENS.has(t) && !/^\d+$/.test(t)) {
      tokens.add(t);
    }
  }
  return [...tokens];
}

function isFormatFact(fact, value) {
  if (
    /^[dmy]{4,}$/i.test(value.replace(/[^a-z]/gi, "")) &&
    /^[a-z]+$/i.test(value)
  ) {
    return true;
  }
  return /\b(format|pattern|ddmm\w*|mmdd\w*|yyyy\w*|combination|digits? of|characters? of|first \d+|last \d+)\b/i.test(
    fact,
  );
}

/**
 * Ordered, de-duplicated password candidates. Ranking is independent of the
 * input order: issuer-matching concrete facts, then other concrete facts, then
 * format-description facts; ties broken by value.
 */
export function extractPasswordCandidates(facts, opts = {}) {
  if (!Array.isArray(facts)) return [];
  const hints = (opts.issuerHints || []).map((h) => h.toLowerCase());
  const exclude = new Set(opts.exclude || []);
  const best = new Map();
  for (const f of facts) {
    if (typeof f !== "string") continue;
    const value = f.match(PASSWORD_RE)?.[1];
    if (!value || exclude.has(value)) continue;
    const lower = f.toLowerCase();
    const issuerMatch = hints.some((h) => lower.includes(h));
    const rank = isFormatFact(f, value) ? 0 : issuerMatch ? 2 : 1;
    if (!best.has(value) || best.get(value) < rank) best.set(value, rank);
  }
  return [...best.entries()]
    .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0))
    .map(([v]) => v);
}

export function extractPasswordFromFacts(facts, opts = {}) {
  return extractPasswordCandidates(facts, opts)[0] || null;
}

// Every amount after a "due" or "balance" label ("Due Date" is not an amount).
const DUE_AMOUNT_RE =
  /\b([a-z ]{0,20}?(?:due|balance))\b(?!\s*date)[^0-9a-z]{0,6}((?:RM|MYR|SGD|S\$|USD|\$)?\s*\d(?:[\d,.]*\d)?)/gi;
const TOTAL_LABEL_RE =
  /\b(?:total(?: amount| payment)? due|amount due|(?:statement|new|outstanding) balance)$/i;
const DUE_DATE_RE = /\bdue date\b\W{0,4}(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2} [a-z]{3,9} \d{4})/i;
// A currency-marked or two-decimal amount anywhere in the body; dates and card digits are neither.
const MONEY_RE =
  /(?:RM|MYR|SGD|S\$|USD|\$)\s*\d[\d,.]*|(?<![\d.,/-])\d[\d,]*[.,]\d{2}(?![.,/-]?\d)/gi;

/**
 * A summary-only statement email: no PDF attached, a total-type due/balance
 * label, and every money amount in the body exactly zero. Returns
 * { amount, dueDate } or null; null keeps the LLM reconciliation path, so any
 * doubt falls back.
 */
export function zeroDueSummary(raw, text) {
  const rawText = Buffer.isBuffer(raw) ? raw.toString("latin1") : String(raw || "");
  if (/application\/pdf|\.pdf\b/i.test(rawText)) return null;
  const matches = [...String(text || "").matchAll(DUE_AMOUNT_RE)];
  if (!matches.some((m) => TOTAL_LABEL_RE.test(m[1].trim()))) return null;
  if (!matches.every((m) => /^[^\d]*0+(?:[.,]0{1,2})?$/.test(m[2].trim()))) return null;
  if ((String(text).match(MONEY_RE) || []).some((amount) => /[1-9]/.test(amount))) return null;
  const total = matches.find((m) => TOTAL_LABEL_RE.test(m[1].trim()));
  return {
    amount: total[2].trim(),
    dueDate: String(text).match(DUE_DATE_RE)?.[1] || null,
  };
}

export class StatementProcessor {
  /**
   * Orchestrates the LLM conversation loop for processing bank statements.
   *
   * @param {object} config - Config instance
   * @param {object} tools - ToolRegistry instance
   */
  constructor(config, tools) {
    this._config = config;
    this._llm = new LLMClient(config);
    this._tools = tools;
  }

  get tools() {
    return this._tools;
  }

  /**
   * Process a statement email through LLM reconciliation.
   *
   * @param {string} msgId - IMAP message ID
   * @param {string|Buffer} rawEmail - raw email source
   * @param {object} imapHandler - IMAP handler with markRead(msgId)
   * @returns {Promise<object>} { action, matched_count?, outlier_count?, details }
   */
  async processStatement(msgId, rawEmail, imapHandler) {
    this._tools.setEmailContext(msgId, rawEmail, imapHandler);

    const raw = Buffer.isBuffer(rawEmail)
      ? rawEmail
      : Buffer.from(rawEmail || "");

    // Extract content, retrying with a different password candidate each time
    let emailText = "";
    const MAX_PASSWORD_RETRIES = 2;
    const issuerHints = deriveIssuerHints(raw);
    const tried = [];
    let facts = null;
    try {
      emailText = await extractEmailContent(raw);
    } catch {
      emailText = String(rawEmail || "");
    }

    for (
      let attempt = 0;
      attempt < MAX_PASSWORD_RETRIES && emailText.includes("[PDF_ENCRYPTED");
      attempt++
    ) {
      if (facts === null) {
        const memResult = await this._tools.executeTool("search_memory", {
          query: [...issuerHints, "statement password"].join(" "),
        });
        facts = (memResult && memResult.results) || [];
      }
      const password = extractPasswordFromFacts(facts, {
        issuerHints,
        exclude: tried,
      });
      if (!password) break;
      tried.push(password);
      try {
        emailText = await extractEmailContent(raw, password);
      } catch {
        // Password didn't work; next iteration tries another candidate
      }
    }

    // Nothing owed and nothing to reconcile needs nothing from the owner, so
    // there is no message; the outcome is still journaled in `details`.
    const zeroDue = zeroDueSummary(raw, emailText);
    if (zeroDue) {
      const notice =
        `Statement email arrived: ${zeroDue.amount} due` +
        (zeroDue.dueDate ? `, due date ${zeroDue.dueDate}` : "") +
        ". No PDF attached, nothing to reconcile.";
      await this._ensureEmailRead();
      return { action: "completed", details: notice };
    }

    const messages = this._buildMessages(emailText, await this._cardAccounts(emailText));
    const toolSchemas = this._tools.getToolSchemas();

    // The summary notify follows a recorded statement or a prior-record hit
    // (the prompt's two closing paths). Once it is sent the owner has the
    // outcome, so a later failure must not report the run as failed (#265).
    let reconciled = false;
    let summary = null;
    const afterSummary = (problem) => {
      logger.warn({ event: "statement_failed_after_summary", error: problem });
      return { action: "completed", details: `${summary}\n(after the summary: ${problem})` };
    };

    try {
      for (let iteration = 0; iteration < MAX_TOOL_ITERATIONS; iteration++) {
        const response = await this._llm.chat(messages, toolSchemas);
        const choice = (response.choices || [{}])[0];
        const finishReason = choice.finish_reason;
        const message = choice.message || {};

        // One assistant message per turn, with its reasoning_content: the
        // DeepSeek fallback rejects a history that drops it (#265).
        const toolCalls = message.tool_calls;
        if (message.content || toolCalls) {
          const assistantMsg = { role: "assistant" };
          if (message.content) assistantMsg.content = message.content;
          if (toolCalls) assistantMsg.tool_calls = toolCalls;
          if (message.reasoning_content) {
            assistantMsg.reasoning_content = message.reasoning_content;
          }
          messages.push(assistantMsg);
        }

        if (!toolCalls) {
          if (finishReason === "stop") {
            const result = {
              action: "completed",
              details: message.content || "",
            };
            await this._ensureEmailRead();
            return result;
          }
          return {
            action: "error",
            details: `Unexpected finish_reason: ${finishReason}`,
          };
        }

        for (const tc of toolCalls) {
          const func = tc.function || {};
          const name = func.name || "";
          let args = {};
          try {
            args = JSON.parse(func.arguments || "{}");
          } catch {}

          let result;
          try {
            result = await this._tools.executeTool(name, args);
          } catch (e) {
            const message = String(e?.message ?? e);
            // A 400 is Actual's request validation; hand it back to the model
            // so it can correct the arguments instead of aborting the run.
            if (!message.startsWith("actual-api 400")) throw e;
            result = { error: message };
          }
          // A recorded statement, or a prior record for this period, both
          // come back with the journal row id.
          if (
            (name === "record_statement" || name === "fetch_statement_history") &&
            result && result.id != null
          ) {
            reconciled = true;
          } else if (name === "notify_user" && reconciled && summary === null) {
            summary = String(args.message || "");
          }
          messages.push({
            role: "tool",
            tool_call_id: tc.id || "",
            content:
              typeof result === "string" ? result : JSON.stringify(result),
          });

          logger.info({
            event: "statement_tool_exec",
            tool: name,
            args: redactSensitive(args),
            result:
              typeof result === "string"
                ? result.slice(0, 200)
                : JSON.stringify(redactSensitive(result)).slice(0, 200),
          });
        }
      }

      if (summary !== null) {
        await this._ensureEmailRead();
        return afterSummary("max tool iterations exceeded");
      }
      const notified = await this._tools.executeTool("notify_user", {
        message:
          "Statement processing exceeded maximum iterations — may be too large or malformed.",
      });
      if (notified) {
        await this._ensureEmailRead();
      } else {
        logger.error({
          event: "notify_user_failed",
          context: "statement_max_iterations",
        });
      }
      return {
        action: "error",
        details: "Max tool iterations exceeded",
      };
    } catch (e) {
      if (summary !== null) {
        await this._ensureEmailRead();
        return afterSummary(String(e).slice(0, 200));
      }
      logger.error({
        event: "statement_processing_failed",
        error: e.message,
      });
      const notified = await this._tools.executeTool("notify_user", {
        message: `Failed processing statement: ${String(e).slice(0, 200)}`,
      });
      if (notified) {
        await this._ensureEmailRead();
      } else {
        logger.error({
          event: "notify_user_failed",
          context: "statement_processing_failed",
          error: e.message,
        });
      }
      return { action: "error", details: String(e).slice(0, 500) };
    }
  }

  async _ensureEmailRead() {
    try {
      await this._tools.executeTool("mark_email_read", {});
      logger.info({ event: "statement_marked_email_read" });
    } catch (e) {
      logger.warn({
        event: "statement_mark_read_failed",
        error: e.message,
      });
    }
  }

  /**
   * The wiki suffix facts ("Card ending NNNN belongs to <account>") for the
   * card numbers printed on this statement. Card product names often differ from
   * the Actual account name, so without these the model cannot find the account.
   */
  async _cardAccounts(text) {
    const printed = new Set(String(text).match(/\b\d{4}\b/g) || []);
    if (!printed.size) return [];
    let facts = [];
    try {
      facts = (await this._tools.executeTool("list_facts", {}))?.facts || [];
    } catch (e) {
      logger.warn({ event: "statement_card_facts_failed", error: e.message });
    }
    return facts.filter((f) => {
      const m = CANONICAL_SUFFIX_RE.exec(String(f).trim());
      return m && printed.has(m[1].slice(-4));
    });
  }

  _buildMessages(statementContent, cardAccounts = []) {
    const known = cardAccounts.length
      ? `Known card accounts (from the wiki; use these to pick each card's account):\n` +
        cardAccounts.map((f) => `- ${f}`).join("\n") +
        "\n\n"
      : "";
    return [
      { role: "system", content: STATEMENT_PROMPT },
      {
        role: "user",
        content: `${known}Process this credit card statement:\n\n${statementContent.slice(0, 60000)}`,
      },
    ];
  }
}
