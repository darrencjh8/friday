---
name: pdf-reading
description: Use whenever you read a PDF, including files the owner uploads in the app, bank and card statements, and email attachments. Scanned pages come back blank from other readers.
version: 1.1.0
author: Hermes Agent
license: MIT-0
metadata:
  hermes:
    tags: [pdf, ocr, statements, uploads]
---

# Reading PDFs

Always read a PDF with `pdftext`, never with pypdf, a Python one-liner or plain `pdftotext`:

```
pdftext /path/to/file.pdf
```

A locked PDF (for example a bank statement) takes the password on stdin:

```
printf %s '<password>' | pdftext /path/to/file.pdf --password-stdin
```

Why: some statements are scanned, so their pages are pictures with no text layer.
Other readers return those pages blank, and the file then looks like it holds only the terms pages (#266).
`pdftext` OCRs those pages, which takes about 10 seconds per scanned page.

Statement passwords are already stored: Bitwarden Secrets Manager holds them as
`STMT_PW_*` secrets, and email intake unlocks statement emails with them on its own.
Never tell the owner a statement password cannot be saved, and never ask for one that
intake already used. A password the owner types in chat only opens the file for this turn.

Pages are separated by a form feed. When a page reads
`[PDF_PAGE_N_IMAGE_ONLY: ...]`, OCR could not read that scanned page. Tell the owner
the page is a scanned image that could not be read. Do not ask for "a clearer PDF".

One unreadable page does not block the rest. When reconciling a statement, match and
book every line you can read, then name the unreadable page and anything it may hold.
Do not stop with "nothing changed" because one page is missing.

## What to do with a financial document

After reading a statement, advice or other financial document the owner sent, read the
wiki page `entities/accounts/document-notes.md`. It has one short section per document type.

- A section matches: follow it. Finish its steps or offer the next one; do not stop at a summary.
- No section matches: ask the owner what to do with this type of document, then offer to
  save the answer as a new short section on that page.
- The page cannot be read: say so, and ask the owner before booking anything.

A section describes what to do. It does not replace the owner's approval for a booking or
a wiki write. Never copy a section into this skill.
