# Shopee payment emails

A forwarded Shopee "Your payment has been confirmed" email is booked by its
**payment method**. What each method does lives in the wiki, not in code.

## Wiki page

`entities/accounts/payment-method-mappings.md`, one table:

| Payment method | Account | Action | Status |
|---|---|---|---|
| `Example Pay Later` | Example Pay Later Account | book | confirmed |
| `Example Card Checkout` | Example Card | book | confirmed |
| `Example Plain Card` |  | skip | confirmed |

- `book` with an account books to that account.
- `skip` drops the email silently. Use it for a method another alert already
  books, so it is not counted twice.
- Only `confirmed` rows count. A `needs-verify` or `rejected` row, an unknown
  action, or a `book` row with no account is ignored, because a route moves money.
- The method is matched on case, spacing and punctuation. Every word of a row's
  method must appear in the email's method, and the longest matching row wins.
- The account is resolved by name in the budget that matches the email's
  currency (`S$` is SGD, `RM` is MYR), so the same name is expected in both.

Each row becomes a fact: `Payment method "X" books to account Y` or
`Payment method "X" is skipped`.

## What happens to an email

1. The classifier recognises a payment confirmation from the body (not the
   sender, which is the forwarder's) and does not ask the model. Any other
   Shopee order email (shipped, delivered, refund, cancelled) is skipped.
2. The payment method is looked up in the wiki. No row: the email is held
   unread with a notification, and books on its next retry once a row exists.
3. The amount is `Amount Paid` (net of vouchers) and is booked negative. A zero
   amount, an unreadable amount, a currency other than SGD/MYR, a missing order
   ID or an account that does not resolve is held, never guessed.
4. A repeat is recognised by order ID (`order_refs` in the dedup journal), not by
   amount, so two real orders of the same amount both book.
5. The merchant is `Shopee`. Payee and category go through the usual Phase 2
   route; the shop and item lines are its evidence. The recipient's name, phone
   and address are never sent.
