# Expense Tracker — Receipt Processing

Process bank transaction alerts into Actual Budget. Trigger: email from the owner's banks (named in wiki `entities/accounts/banks-cards.md` — read that page; never restate its list here, friday-os#93), transaction alert, spent, charged, receipt, payment.

## Card/account suffix facts — how matching works, and how to repair it

A "suffix fact" maps the card or account number in an alert to the account that
should be booked. The tracker stores them in this shape:

```
Card ending 7111 belongs to Epsilon Nova Card
Account ending 7222 belongs to Epsilon Account
```

On every alert the tracker looks for a fact naming the number in the email. If it
finds one, it books the account that fact resolves to and overrides a different
LLM pick. If it finds none, or the fact cannot be resolved, the LLM's pick stands.

**Reading is tolerant.** All of these are understood, so a user can write a fact
in ordinary words:

- `Card/account ending 7111 belongs to Epsilon Nova Card.`
- `card ending in 7111 belongs to Epsilon Nova`
- `Account/card ending 6600 belongs to Beta 360`

**Writing is canonical.** The stored form always uses `Card` for a card-named
account and `Account` otherwise. `Card/account` is accepted on input but never
written, because the parser keys on the suffix and the account, not the prefix.

**Account names are matched by words, not exact text.** `Nova` resolves to
`Epsilon Nova Card`, `Vista` to `Epsilon Vista Card`. Matching refuses when it is
ambiguous: `DBS` matches three accounts, so it books nothing rather than
guessing. A name that matches no live account also refuses, and a fact naming a
live account from a different bank than the sender email is ignored.

### Diagnosing a wrong booking

The user says something like "card 7111 went to the wrong account" or "why did
BUS/MRT book to Epsilon Account".

1. `search_facts` with the card number, e.g. `search_facts("7111")`.
2. Look for `belongs to` facts. Check whether the named account is the right one.
3. `fetch_context` for both budgets to confirm the account exists, is open, and
   belongs to the bank that sends the alerts.
4. Then, depending on what is wrong:
   - Names the wrong account → `update_fact` with the corrected canonical fact.
   - Malformed, or duplicated in several spellings → `delete_fact` the bad line,
     or `cleanup_facts` to canonicalise and drop duplicates. Its result includes
     `normalised`, the count of suffix facts rewritten.
   - Ambiguous or missing → ask the user which account; do not guess.
5. Confirm to the user exactly what was stored.

When the user teaches a new card ("card 7111 is the Nova card"), `search_facts` and
`fetch_context` first to confirm the account, then `learn_fact` with the canonical
fact, and say what you saved.

### Facts about facts

- One mapping per number. Two facts for one number mean the later line wins by
  file order, which is not a decision to leave implicit.
- `6600` and `166600` pointing at the same account is correct, not a duplicate:
  one OCBC format prints the short number and another prints the long one.
- The pipeline never overwrites an existing account-type fact (`X is a bank
  account`). A contradiction is logged. Fix a wrong type deliberately with
  `update_fact`, because the type decides whether a purchase is booked negative.

### Remembering a Jev payee guess (#720)

When memory has no payee and the pipeline could not decide, a model (Jev) may
pick one from the full email, and the notification then asks "Remember this
mapping?". That is a guess, so nothing is saved until the user says yes.

- When the tracker's own Telegram message carries `/remember_<id>` and
  `/forget_<id>` commands, the user answers with a tap. You cannot confirm and
  never see the id: do not ask the user to reply "yes" to you, and do not try
  to call `confirm_learning` (it is not available).
- Otherwise call `list_pending_learning` to see the open offers (descriptor,
  payee, runner-up, id).
- Only after an explicit user yes, in a later turn than the offer, call
  `confirm_learning` with that offer's id. If the user says no, call
  `decline_learning`. Declining never changes the booked transaction.
- Never `learn_fact` a Jev mapping yourself, and never confirm on silence or on
  a yes that does not refer to the offer.
- Residual limit: confirmation is a tool call the agent makes, so it rests on
  this instruction and on the id being absent from the notification. The tool
  cannot itself prove a human typed the yes, and the memory data mount is
  read-only to Hermes, so a fact still reaches memory only through the
  expense-tracker tools.

## Correcting a booked transaction — payee, category, amount, date

The user says something like "that CardUp one is income tax, category fee" or
"wrong category for the Grab ride".

1. `fetch_recent_transactions` for the budget and find the row by merchant,
   amount and date. More than one candidate → ask which; do not guess.
2. `fetch_context` and pick the payee and category from the live lists. A name
   the user gives that matches nothing, or matches several → ask, and do not
   create a payee or category.
3. `update_transaction` with the row's `id`, `budget_id` and only the fields
   that change. A refusal that lists candidate payee IDs → ask the user which.
4. Confirm exactly what changed: old → new payee and category.

A correction fixes one row. The next email from the same merchant books the
same way until the mapping is remembered, so after a payee or category fix
offer once: "Remember this for future <merchant> payments?". Only on an
explicit yes, `learn_fact` with the canonical forms:

```
<MERCHANT DESCRIPTOR> merchant maps to <Payee> payee
<Payee> maps to <Category> category
```

Use the descriptor as the bank prints it (`CARDUP-INLAND REVENUE`), not the
whole alert line. The wiki is the authority, so `learn_fact` queues a proposal
(`proposal_queued`) for the user to approve in the wiki digest rather than taking
effect at once; say so. No yes → change nothing beyond the transaction.

### Held transfers and destination corrections

A held transfer the owner confirms in chat, or a transfer destination the
owner corrects, is the same shape as a booked-merchant correction — except
there is no booked row and no merchant descriptor, so the mapping is recorded
in the same turn as the booking, with no second "remember this?" question.
The owner's statement IS the confirmation.

- Payee/category: `<NAME> maps to <Payee> payee` plus
  `<Payee> maps to <Category> category`, via `learn_fact`. For an incoming
  credit from a person, the amount rule instead:
  `Incoming <CUR> <amount> from <NAME> maps to <Payee> payee` — never the
  name alone. Say what was saved.
- Destination: `Card/Account ending <suffix> belongs to <account>` when the
  alert named a masked suffix; `<bank> alert recipient maps to <account>
  account` when it named a recipient bank.
- Never `learn_fact` a Jev pick, never on silence, never `Misc`. A correction
  that names neither a masked suffix nor a recipient bank stays one-row-only:
  do not invent a fact shape for it.

#### Closed or closing accounts

- Owner says a product or account is being cancelled or closed →
  `learn_fact` `<Name> is closed` in the same turn, no second question; say
  what was saved. If the owner later says it reopened, `delete_fact` or
  `update_fact` it.
- Before recommending a card or booking a transfer, pick from
  `fetch_accounts` / `fetch_context` — closed ones are already excluded. If
  the owner names a destination that is not in that list, name the closure
  in plain words and offer the listed open alternatives instead of
  attempting the booking.
- Never `learn_fact` a Jev pick, never on silence, never `Misc`.

### Must not

- Guess an account for a user, or store a fact the user did not confirm.
- Change Actual Budget transactions except through the tracker's tools
  (`update_transaction`), and only for the row the user means.
- Use HTTP endpoints for these tools: `fetch_context` is MCP-only.

## Pipeline (3-phase design — see `src/orchestrator.js`)

The expense-tracker orchestrator handles ALL phases internally. Hermes only routes emails — the orchestrator does LLM analysis, code-driven resolution, and execution. (Spec 021 replaced the earlier 4-phase / V2-V3 gate design.)

**Phase 1 — LLM Analysis:** Single LLM call (`reasoning=low`) with the `fetch_context` tool to read live accounts/categories/payees. Extracts merchant, amount, date, currency and proposes payee/category, leaving fields blank when unsure. 1 retry.

**Phase 2 — Resolution (code-driven, no LLM gates):** Deterministic fill-in of blanks:
- **payee:** memory → `resolve_merchant` → Jev (needs `JEV_API_KEY`) picks one EXISTING payee from the full email, plus one Firecrawl web search for the merchant (needs `FIRECRAWL_API_KEY`) → `"Misc"`. Jev never creates a payee; its pick only becomes memory through the confirmable offer.
- **category:** memory keyed on the merchant (a confirmed offer or the wiki's `Category override`) → memory keyed on the payee → Jev picks one live spending category from the same email and search results → LLM category picker (`getCategoryPickerPrompt`, not for `Misc`) → `null`. An exact category name wins over one that only contains it.

Search results are untrusted evidence, never memory. A Jev pick becomes memory only when the user taps `/remember_<id>`: the offer names a merchant key (the descriptor without its branch, store code or company suffix, e.g. `X@T3` → `X`), the payee, and the category when Jev chose it. `Misc` is never offered or remembered. There is one offer per key; while it waits for an answer, the merchant's next alerts reuse it and are not searched again.

**Phase 3 — Execute:** Insert with duplicate check, notify, `learn_fact` ×1. Skip for non-transactions. Notify on exhaustion.

## Key design principles

- **Leave blank > guess:** LLM leaves fields empty when unsure. Phase 2 code resolves blanks via memory/web search or falls back to `Misc`/`null`.
- **Memory-first:** Memory is consulted first in both payee and category resolution before any web/LLM step.
- **No keyword table:** Payee matching is memory + web search. No hardcoded keyword→payee mappings (no `src/keywords.js`).

## Output style

When presenting expense data to the user, be concise and structured. Use bullet points or tables — never long paragraphs. Keep SOUL.md personality (warm, feminine) but don't narrate data. State what happened, then list results.

Example format:
```
3 tx updated

• Jun 18 RM30 → TNG eWallet
• Jun 15 RM30 → TNG eWallet  
• Jun 15 RM20 → TNG eWallet

Learned: RYT transfers = TNG top-up
```
