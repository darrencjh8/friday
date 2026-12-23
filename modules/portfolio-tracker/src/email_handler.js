/**
 * Email handler for the portfolio tracker.
 * Ported 1:1 from src/extractors/email_extractor.py
 *
 * Parses MIME emails, extracts text/html content, handles PDF attachments.
 */

import { parseDocument, DomUtils } from "htmlparser2";
import { extractPdfText } from "./pdf_extractor.js";

// ponytail: htmlparser2+DomUtils (domutils 4) instead of cheerio, whose
// latest release still pins domutils 3 (friday-os#457); only tag/text
// extraction was ever used. Upgrade path: back to cheerio if it ships
// domutils >=4 and richer selectors are needed.
function htmlBodyText(html) {
    const doc = parseDocument(html);
    // Whole document, not first <body>: htmlparser2 does not merge repeated
    // <body> elements (two HTML parts) or move stray text into the body the
    // way cheerio/parse5 did, so body-only extraction drops amounts silently.
    for (const tag of ["script", "style", "title"])
        DomUtils.getElementsByTagName(tag, doc).forEach(DomUtils.removeElement);
    return DomUtils.textContent(doc);
}

/**
 * Extract clean text content from a raw email (RFC 2822).
 * @param {Buffer|string} rawEmail - Raw email bytes or string
 * @param {string|null} [password] - Optional password for encrypted PDF attachments
 * @returns {Promise<string>}
 */
export async function extractEmailContent(rawEmail, password = null) {
    const raw = Buffer.isBuffer(rawEmail)
        ? rawEmail
        : Buffer.from(rawEmail, "utf8");

    let msg;
    try {
        // Use mailparser for proper MIME parsing
        const { simpleParser } = await import("mailparser");
        msg = await simpleParser(raw);
    } catch {
        // Fallback: basic parsing
        return fallbackExtract(raw);
    }

    const resultParts = [];

    // Header
    if (msg.from) {
        resultParts.push(`From: ${msg.from.text || msg.from}`);
    }
    if (msg.subject) {
        resultParts.push(`Subject: ${msg.subject}`);
    }
    if (msg.from || msg.subject) {
        resultParts.push("");
    }

    // Text body
    if (msg.text) {
        resultParts.push(msg.text.trim());
    } else if (msg.html) {
        // Strip HTML if no plain text
        const text = htmlBodyText(msg.html);
        resultParts.push(text.replace(/\s+/g, " ").trim());
    } else {
        resultParts.push("[No readable text content]");
    }

    // PDF attachments
    const pdfTexts = [];
    if (msg.attachments) {
        for (const att of msg.attachments) {
            if (att.contentType === "application/pdf") {
                const pdfBytes = att.content;
                if (pdfBytes) {
                    const pdfText = await extractPdfText(
                        Buffer.isBuffer(pdfBytes)
                            ? pdfBytes
                            : Buffer.from(pdfBytes),
                        password,
                    );
                    // Surface ALL results — including [PDF_ENCRYPTED] /
                    // [PDF_OCR_*] / [PDF_EXTRACTION_ERROR] sentinels — so the
                    // LLM can react (e.g. look up the password and retry).
                    if (pdfText) {
                        pdfTexts.push(pdfText);
                    }
                }
            }
        }
    }

    if (pdfTexts.length > 0) {
        resultParts.push("\n--- PDF ATTACHMENT ---\n");
        resultParts.push(...pdfTexts);
    }

    return cleanText(resultParts.join("\n"));
}

/**
 * Fallback extraction when mailparser fails.
 */
function fallbackExtract(raw) {
    const text = raw.toString("utf8");
    try {
        return htmlBodyText(text).replace(/\s+/g, " ").trim();
    } catch {
        return text
            .replace(/<[^>]*>/g, "")
            .replace(/\s+/g, " ")
            .trim();
    }
}

/**
 * Clean extracted text: strip signature markers, collapse whitespace, truncate.
 */
function cleanText(text, maxLength = 8000) {
    const lines = text.split("\n");
    const cleaned = [];
    for (const line of lines) {
        const stripped = line.trim();
        // Stop at signature marker
        if (stripped.startsWith("-- ") || stripped === "--") break;
        cleaned.push(stripped);
    }
    let result = cleaned.join("\n");
    // Collapse 3+ consecutive newlines to 2
    result = result.replace(/\n{3,}/g, "\n\n");
    if (result.length > maxLength) {
        result = result.slice(0, maxLength) + "\n\n[TRUNCATED]";
    }
    return result;
}
