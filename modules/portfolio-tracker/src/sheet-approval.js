/**
 * The owner's approval for writing the portfolio figures to the sheet.
 *
 * Google asks for a person's approval before it changes a shared sheet
 * (https://developers.google.com/workspace/guides/mcp-elicitation). The sync
 * collects Google's questions and shows them, with the figures, as one card in
 * Dots. Only the owner's tap, signed by the Hermes learning-commands plugin,
 * makes this module answer yes. Without a tap nothing is written, and the next
 * sync replaces the card.
 */
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { mintOfferId, sendOffer, verifyLoanAnswer } from "./loan-accounts.js";

// Google drops an unanswered question after 7 days.
const TTL_MS = 7 * 24 * 60 * 60 * 1000;
const same = (a, b) => typeof a === "number" && Math.abs(a - b) < 0.005;
const log = (event, data) => console.log(JSON.stringify({ event, ...data }));

/** Cells that touch each other in one column become one range, so one question covers them. */
export function groupCells(cells) {
    const parsed = cells.map((c) => {
        const m = /^((?:.+!)?[A-Z]+)([1-9]\d*)$/.exec(c.cell);
        if (!m) throw new Error(`'${c.cell}' is not a single cell`);
        return { ...c, column: m[1], row: Number(m[2]) };
    });
    parsed.sort((a, b) => (a.column === b.column ? a.row - b.row : a.column < b.column ? -1 : 1));
    const groups = [];
    for (const { column, row, ...cell } of parsed) {
        const last = groups.at(-1);
        if (last?.column === column && last.row === row) throw new Error(`${cell.cell} is mapped twice`);
        if (last?.column === column && last.row + 1 === row) {
            last.cells.push(cell);
            last.row = row;
        } else {
            groups.push({ column, row, cells: [cell] });
        }
    }
    return groups.map(({ column, row, cells: list }) => ({
        range: list.length === 1 ? list[0].cell : `${list[0].cell}:${column.split("!").pop()}${row}`,
        cells: list,
    }));
}

/** One line, and no slash: a slash could put a command of its own in the card. */
const plain = (text) => String(text).replace(/[/\s]+/g, " ").trim().slice(0, 300);

export class SheetApproval {
    constructor({ client, path, offerUrl, secret, fetchImpl = fetch }) {
        Object.assign(this, { client, path, offerUrl, secret, fetchImpl });
    }

    _read() {
        return existsSync(this.path) ? JSON.parse(readFileSync(this.path, "utf8")) : { pending: null, last: null };
    }

    _write(doc) {
        mkdirSync(dirname(this.path), { recursive: true });
        writeFileSync(`${this.path}.tmp`, JSON.stringify(doc));
        renameSync(`${this.path}.tmp`, this.path);
    }

    /**
     * Ask the owner to approve these cells: [{cell, value, label}].
     * Returns {awaiting: [cell], previous}; awaiting is empty when the sheet already
     * shows the figures. Throws when Google or Dots could not be asked.
     */
    async request(cells) {
        const { pending, last } = this._read();
        const previous = pending
            ? { outcome: "not answered", at: pending.createdAt }
            : last && last.outcome !== "written" ? last : null;
        // An older card must not write older figures, whatever happens below.
        this._write({ pending: null, last: previous });

        const requests = [];
        for (const group of groupCells(cells)) {
            const now = await this.client.readColumn(group.range);
            if (group.cells.every((c, i) => same(now[i], c.value))) continue;
            const { question, state } = await this.client.requestWrite(group.range, group.cells.map((c) => [c.value]));
            requests.push({ ...group, question, state });
        }
        if (!requests.length) {
            this._write({ pending: null, last: null });
            return { awaiting: [], previous };
        }

        const id = mintOfferId();
        const asked = requests.flatMap((r) => r.cells);
        const figures = asked.map((c) => `${plain(c.label)} ${c.value.toLocaleString("en-US")} (${plain(c.cell)})`);
        const questions = [...new Set(requests.map((r) => plain(r.question)))];
        // Saved first: a card must never arrive before its answer can be matched.
        this._write({ pending: { id, createdAt: new Date().toISOString(), requests }, last: null });
        const sent = Boolean(this.offerUrl && this.secret) && await sendOffer({
            url: this.offerUrl, secret: this.secret, fetchImpl: this.fetchImpl,
            message: `New SGD figures for the sheet: ${figures.join(", ")}. Google asks: ${questions.join(" ")} ` +
                `Tap /sheet_${id.toLowerCase()} or /nosheet_${id.toLowerCase()}.`,
        });
        if (!sent) {
            this._write({ pending: null, last: previous });
            throw new Error("the approval card could not be sent to Dots");
        }
        log("sheet_approval_requested", { ranges: requests.map((r) => r.range) });
        return { awaiting: asked.map((c) => c.cell), previous };
    }

    /** Apply the owner's answer once. Returns null for an unknown, replaced or expired card. */
    async answer(id, approved) {
        const doc = this._read();
        const { pending } = doc;
        if (!pending || pending.id !== id || Date.now() - Date.parse(pending.createdAt) >= TTL_MS) return null;
        const finish = (outcome, errors = []) => {
            const last = { outcome, at: new Date().toISOString(), errors };
            // A sync may have asked again meanwhile; keep its card.
            this._write({ pending: this._read().pending, last });
            log("sheet_approval_answered", last);
            return last;
        };
        // Taken before the write, so a second tap or a crash cannot send it twice.
        this._write({ pending: null, last: { outcome: "failed", at: new Date().toISOString(), errors: ["interrupted"] } });
        if (!approved) return finish("refused");

        const errors = [];
        for (const { range, cells, state } of pending.requests) {
            let failure = "";
            try {
                await this.client.confirmWrite(range, cells.map((c) => [c.value]), state);
            } catch (e) {
                failure = e.message;
            }
            // The sheet decides: a lost reply can hide a write that worked.
            try {
                const now = await this.client.readColumn(range);
                const wrong = cells.filter((c, i) => !same(now[i], c.value)).map((c) => c.cell);
                if (wrong.length) errors.push(`${wrong.join(", ")} not updated: ${failure || "the sheet still shows another value"}`);
            } catch (e) {
                errors.push(`${cells.map((c) => c.cell).join(", ")} not checked: ${failure || e.message}`);
            }
        }
        if (errors.length) console.error(`Sheet write failed: ${errors.join("; ")}`);
        return { ...finish(errors.length ? "failed" : "written", errors), cells: pending.requests.flatMap((r) => r.cells).length };
    }
}

/**
 * Express handler for POST /sheet/answer, signed like /loan/answer: the signature
 * covers the action, so an answer to one route is worthless on the other.
 * `approval` is a function, so bad Google settings fail one answer, not the start.
 */
export function createSheetAnswerHandler({ approval, token }) {
    return async (req, res) => {
        const fail = (status, reason) => res.status(status).json({ ok: false, reason });
        try {
            const { id: rawId, action } = req.body || {};
            const id = typeof rawId === "string" ? rawId.toUpperCase() : "";
            if (!["sheet", "nosheet"].includes(action) ||
                !verifyLoanAnswer(req.get("X-Loan-Signature"), action, id, token)) {
                return fail(403, "forbidden");
            }
            const done = await approval().answer(id, action === "sheet");
            if (!done) return fail(404, "expired");
            return res.json({ ok: true, result: `sheet-${done.outcome}`, cells: done.cells, errors: done.errors });
        } catch (e) {
            console.error(`Sheet answer failed: ${e.message}`);
            return fail(500, "error");
        }
    };
}
