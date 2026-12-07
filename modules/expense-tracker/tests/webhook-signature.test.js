import { describe, expect, it } from "vitest";
import { createHmac } from "crypto";
import { webhookSignatureHeaders } from "../src/learning-notify.js";

// The Hermes gateway (v0.23.6+) rejects the body-only V1 HMAC as replayable and
// verifies V2: hex HMAC-SHA256 of "<timestamp>.<body>" with X-Webhook-Timestamp.
describe("webhookSignatureHeaders", () => {
    it("signs '<timestamp>.<body>' with an epoch-seconds timestamp, keeping V1 alongside", () => {
        const body = JSON.stringify({ message: "hello" });
        const now = Date.UTC(2026, 11, 7, 1, 2, 3) + 500; // sub-second part is dropped
        const seconds = String(Date.UTC(2026, 11, 7, 1, 2, 3) / 1000);
        const headers = webhookSignatureHeaders("sekret", body, now);
        expect(headers["X-Webhook-Timestamp"]).toBe(seconds);
        expect(headers["X-Webhook-Signature-V2"]).toBe(
            createHmac("sha256", "sekret").update(`${seconds}.${body}`).digest("hex"),
        );
        expect(headers["X-Webhook-Signature"]).toBe(createHmac("sha256", "sekret").update(body).digest("hex"));
    });
});
