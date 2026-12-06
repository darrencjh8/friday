import { describe, it, expect } from "vitest";
import {
    isShopeeOrderEmail,
    isShopeePaymentConfirmation,
    parseShopeePayment,
    routeForPaymentMethod,
    shopeeEvidenceText,
} from "../src/shopee.js";
import { email } from "./helpers/shopee-email.js";

describe("parseShopeePayment", () => {
    it("reads the payment fields", () => {
        const p = parseShopeePayment(email());
        expect(p).toMatchObject({
            order_ids: ["260000AAAAAAAA"],
            sellers: ["demoshop"],
            items: ["Demo Ceramic Mug"],
            payment_method: "SPayLater",
            date: "2026-12-05",
            currency: "SGD",
            amount_cents: 1234,
        });
    });

    it("reads an RM amount with a thousands comma as MYR", () => {
        const p = parseShopeePayment(email({ amount: "RM1,234.50" }));
        expect(p.currency).toBe("MYR");
        expect(p.amount_cents).toBe(123450);
    });

    it("gives a null amount for another currency", () => {
        const p = parseShopeePayment(email({ amount: "Rp 50.000" }));
        expect(p.currency).toBe("");
        expect(p.amount_cents).toBeNull();
    });

    it("reads a multi-order checkout as one payment", () => {
        const p = parseShopeePayment(
            email({ orders: [["260000AAAAAAAA", "shopa", "Item A"], ["260000BBBBBBBB", "shopb", "Item B"]] }),
        );
        expect(p.order_ids).toEqual(["260000AAAAAAAA", "260000BBBBBBBB"]);
        expect(p.sellers).toEqual(["shopa", "shopb"]);
        expect(p.items).toEqual(["Item A", "Item B"]);
    });

    it("reads a payment method with a long label", () => {
        expect(parseShopeePayment(email({ method: "Mari Credit Card Instant Checkout" })).payment_method).toBe(
            "Mari Credit Card Instant Checkout",
        );
    });

    it("works on flattened text and behind a forward wrapper", () => {
        const wrapped = `---------- Forwarded message ---------\nFrom: Shopee <info@mail.shopee.sg>\nSubject: Fwd: Your payment has been confirmed\n\n${email()}`;
        expect(parseShopeePayment(wrapped.replace(/\n/g, " "))?.payment_method).toBe("SPayLater");
        expect(parseShopeePayment(wrapped)?.amount_cents).toBe(1234);
    });

    it("reads $ and SGD amounts as SGD and a numeric payment date", () => {
        expect(parseShopeePayment(email({ amount: "$12.34" })).currency).toBe("SGD");
        expect(parseShopeePayment(email({ amount: "SGD 12.34" })).amount_cents).toBe(1234);
        expect(parseShopeePayment(email({ date: "05/12/2026 16:43" })).date).toBe("2026-12-05");
        expect(parseShopeePayment(email({ date: "2026-12-05 16:43:51" })).date).toBe("2026-12-05");
        expect(parseShopeePayment(email({ date: "sometime" })).date).toBe("2026-12-05"); // falls back to Order Date
    });

    it("keeps a seller name with spaces whole", () => {
        const p = parseShopeePayment(email({ orders: [["260000AAAAAAAA", "Mega Store Official", "Item A"]] }));
        expect(p.sellers).toEqual(["Mega Store Official"]);
    });

    it("never reads the delivery details into an item, even when an item has no variation", () => {
        const body = `Your payment for order #260000AAAAAAAA has been confirmed. Shopee
| Order ID: | #260000AAAAAAAA |
| Seller: | shopa |
| 1. Item With No Variation |
| Quantity: | 1 |
| Price: | S$5.00 |
| Order ID: | #260000BBBBBBBB |
| Seller: | shopb |
| 1. Second Item |
| Variation: | Red |
DELIVERY DETAILS
| Recipient Name: | Demo Person |
| Phone Number: | 6500000000 |
| Shipping Address: | 1 EXAMPLE ROAD, SG, 000000 |
PAYMENT DETAILS
| Payment Method: | SPayLater |
| Payment Date: | 05 Dec 2026 16:43:51 |
| Amount Paid: | S$12.34 |`;
        const p = parseShopeePayment(body);
        expect(p.items).toEqual(["Item With No Variation", "Second Item"]);
        expect(JSON.stringify(p)).not.toMatch(/Demo Person|6500000000|EXAMPLE ROAD/);
        expect(shopeeEvidenceText(p)).not.toMatch(/Demo Person|6500000000|EXAMPLE ROAD/);
    });

    it("is null for a delivered email", () => {
        expect(parseShopeePayment(email({ confirmed: false }))).toBeNull();
    });

    it("is null for a bank alert that mentions Shopee", () => {
        expect(parseShopeePayment("Card Number XXXX-5748 Transaction Amount SGD5.86 Description SHOPEE SG MP")).toBeNull();
    });
});

describe("email kind", () => {
    it("tells a confirmation from other Shopee order emails", () => {
        expect(isShopeePaymentConfirmation(email())).toBe(true);
        expect(isShopeeOrderEmail(email({ confirmed: false }))).toBe(true);
        expect(isShopeePaymentConfirmation(email({ confirmed: false }))).toBe(false);
    });

    it("does not treat a bank alert as a Shopee order email", () => {
        expect(isShopeeOrderEmail("Transaction Amount SGD5.86 Description SHOPEE SG MP")).toBe(false);
    });
});

describe("shopeeEvidenceText", () => {
    it("keeps items and seller but not the delivery details", () => {
        const text = shopeeEvidenceText(parseShopeePayment(email()));
        expect(text).toContain("Demo Ceramic Mug");
        expect(text).toContain("demoshop");
        expect(text).not.toMatch(/Demo Person|6500000000|EXAMPLE ROAD/);
    });
});

describe("routeForPaymentMethod", () => {
    const facts = [
        'Payment method "SPayLater" books to account Pay Later Demo',
        'Payment method "Mari Credit Card Instant Checkout" books to account Mari Demo',
        'Payment method "Credit/Debit Card" is skipped',
        "Toast Box maps to Food payee",
    ];

    it("books a mapped method to its account", () => {
        expect(routeForPaymentMethod(facts, "SPayLater")).toEqual({ action: "book", account: "Pay Later Demo" });
    });

    it("skips a method the wiki marks skipped", () => {
        expect(routeForPaymentMethod(facts, "Credit/Debit Card")).toEqual({ action: "skip" });
    });

    it("ignores case, spacing and punctuation", () => {
        expect(routeForPaymentMethod(facts, "  spaylater ")).toEqual({ action: "book", account: "Pay Later Demo" });
        expect(routeForPaymentMethod(facts, "credit / debit card")).toEqual({ action: "skip" });
    });

    it("lets the longest key win so a short key cannot capture a longer method", () => {
        const withShort = [...facts, 'Payment method "Credit Card" books to account Wrong'];
        expect(routeForPaymentMethod(withShort, "Mari Credit Card Instant Checkout")).toEqual({
            action: "book",
            account: "Mari Demo",
        });
        expect(routeForPaymentMethod(withShort, "Credit/Debit Card")).toEqual({ action: "skip" });
    });

    it("is null for a method with no row", () => {
        expect(routeForPaymentMethod(facts, "ShopeePay")).toBeNull();
        expect(routeForPaymentMethod([], "SPayLater")).toBeNull();
    });
});
