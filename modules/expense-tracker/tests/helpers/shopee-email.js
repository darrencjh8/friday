/** Synthetic Shopee emails: made-up order IDs, shops, items and amounts. */
export function email({ method = "SPayLater", amount = "S$12.34", orders = [["260000AAAAAAAA", "demoshop", "Demo Ceramic Mug"]], date = "05 Dec 2026 16:43:51", confirmed = true } = {}) {
    const blocks = orders
        .map(
            ([id, seller, item]) => `| Order ID: | [ #${id} ](https://example.test/o) |
| Order Date: | 05 Dec 2026 16:43:44 |
| Seller: | [ ${seller} ](https://example.test/s) |
| 1. ${item} |
| Variation: | White |
| Quantity: | 1 |
| Price: | S$20.00 |`,
        )
        .join("\n");
    const lead = confirmed
        ? "Hi demo, Your payment for order [#260000AAAAAAAA](x) has been confirmed. The seller has also been notified."
        : "Hi demo, Your order #260000AAAAAAAA has been delivered.";
    return `${lead}
ORDER DETAILS
${blocks}
| Merchandise Subtotal: | S$20.00 |
| Shopee Voucher Discount: | S$5.00 |
| Total Payment: | ${amount} |
DELIVERY DETAILS
| Recipient Name: | Demo Person |
| Phone Number: | 6500000000 |
| Shipping Address: | 1 EXAMPLE ROAD, SG, 000000 |
PAYMENT DETAILS
| Payment Method: | ${method} |
| Payment Date: | ${date} |
| Amount Paid: | ${amount} |
WHAT'S NEXT
Kindly wait for your shipment. Cheers, Shopee Team`;
}

