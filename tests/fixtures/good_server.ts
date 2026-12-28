// A TypeScript server with clean tool definitions. Parsed by tests, never run.
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

const server = new McpServer({ name: "billing", version: "1.0.0" });

server.registerTool(
  "refund_payment",
  {
    title: "Refund payment",
    description:
      "Refund a card payment in full or in part. Use when a customer asks for their money " +
      "back. Returns the refund id, e.g. re_9. Fails with an error when the payment does not " +
      "exist or was already refunded.",
    inputSchema: {
      paymentId: z.string().describe("Id of the payment to refund, e.g. pay_42."),
      amountCents: z
        .number()
        .int()
        .optional()
        .describe("Amount to refund in cents. Leave out for a full refund."),
    },
    outputSchema: { refundId: z.string() },
    annotations: { destructiveHint: true, readOnlyHint: false },
  },
  async ({ paymentId }) => ({
    content: [{ type: "text", text: paymentId }],
    structuredContent: { refundId: paymentId },
  }),
);

server.registerTool(
  "list_invoices",
  {
    description:
      "List a customer's invoices, newest first. Use to answer billing questions. " +
      "Returns the invoice ids.",
    inputSchema: { customerId: z.string().describe("Customer id, e.g. cus_7.") },
    outputSchema: { invoiceIds: z.array(z.string()) },
    annotations: { readOnlyHint: true },
  },
  async () => ({ content: [], structuredContent: { invoiceIds: [] } }),
);
