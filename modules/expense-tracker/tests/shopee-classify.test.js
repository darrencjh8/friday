import { describe, it, expect, vi, beforeEach } from "vitest";
import { email } from "./helpers/shopee-email.js";

const mockCreate = vi.fn();
vi.mock("openai", () => ({
  default: vi.fn(function () {
    return { chat: { completions: { create: mockCreate } }, responses: { create: mockCreate } };
  }),
}));
vi.mock("../src/extractors.js", () => ({
  extractEmailContent: vi.fn((raw) => String(raw)),
}));

import { classifyEmail } from "../src/classify.js";

const config = { llmApiKey: "k", llmBaseUrl: "https://api.deepseek.com/v1", llmModel: "m" };

beforeEach(() => vi.clearAllMocks());

describe("classifyEmail: Shopee order emails", () => {
  it("sends a payment confirmation to booking without asking the model", async () => {
    mockCreate.mockResolvedValue({ choices: [{ message: { content: "skip" } }] });
    expect(await classifyEmail(email(), "Fwd: Your payment has been confirmed", "me@example.test", config)).toBe(
      "transaction",
    );
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it("drops every other Shopee order email without asking the model", async () => {
    expect(await classifyEmail(email({ confirmed: false }), "Your order has been delivered", "me@example.test", config)).toBe(
      "skip",
    );
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it("still asks the model about a bank alert that mentions Shopee", async () => {
    mockCreate.mockResolvedValue({ choices: [{ message: { content: "transaction" } }] });
    await classifyEmail("Transaction Amount SGD5.86 Description SHOPEE SG MP", "Card alert", "alerts@example.test", config);
    expect(mockCreate).toHaveBeenCalled();
  });
});
