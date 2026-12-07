import { describe, expect, it } from "vitest";
import { createHmac } from "crypto";
import { webhookSignatureHeaders } from "../src/learning-notify.js";

// The Hermes gateway (v0.23.6+) rejects the body-only V1 HMAC as replayable and
// verifies V2: hex HMAC-SHA256 of "<timestamp>.<body>" with X-Webhook-Timestamp.
describe("webhookSignatureHeaders", () => {
    it("signs '<timestamp>.<body>' with an epoch-seconds timestamp, keeping V1 alongside", () => {
        const body = JSON.stringify({ message: "hello" });
        const headers = webhookSignatureHeaders("sekret", body, 1796609001500);
        expect(headers["X-Webhook-Timestamp"]).toBe("1796609001");
        expect(headers["X-Webhook-Signature-V2"]).toBe(
            createHmac("sha256", "sekret").update(`1796609001.${body}`).digest("hex"),
        );
        expect(headers["X-Webhook-Signature"]).toBe(createHmac("sha256", "sekret").update(body).digest("hex"));
    });
});
