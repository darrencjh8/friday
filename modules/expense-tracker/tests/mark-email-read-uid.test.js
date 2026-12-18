/**
 * The model often sends an optional number as 0. For mark_email_read that meant
 * "Invalid uid", and the statement summary then told the owner the email could
 * not be marked read even though intake marks it read itself.
 */
import { describe, it, expect, vi } from "vitest";
import { ToolRegistry } from "../src/tools.js";

describe("mark_email_read uid", () => {
    it("treats uid 0 as omitted and marks the current email", async () => {
        const registry = new ToolRegistry({}, null);
        const mailbox = { markRead: vi.fn(async () => {}) };
        registry.setEmailContext("req-1", "", mailbox);

        await expect(registry.executeTool("mark_email_read", { uid: 0 })).resolves.toBe(true);
        expect(mailbox.markRead).toHaveBeenCalledWith("req-1");
    });

    it("still rejects a negative or non-integer uid", async () => {
        const registry = new ToolRegistry({}, null);
        registry.setEmailContext("req-1", "", { markRead: vi.fn() });

        await expect(registry.executeTool("mark_email_read", { uid: -3 })).resolves.toMatchObject({
            error: expect.stringMatching(/Invalid uid/),
        });
    });
});
