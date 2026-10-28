import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ChatPanel } from "@/components/chat-panel";
import {
  ApiClient,
  ApiError,
  type Conversation,
  type Message,
} from "@/lib/api/client";
const conversation: Conversation = {
  id: "conversation",
  title: "Test conversation",
  document_ids: ["doc"],
  scope_available: true,
  created_at: "2026-10-28T10:00:00Z",
  updated_at: "2026-10-28T10:00:00Z",
};
function message(
  role: "user" | "assistant",
  overrides: Partial<Message> = {},
): Message {
  return {
    id: role,
    conversation_id: "conversation",
    role,
    content: role === "user" ? "Explain this" : "The page shows a rotation.",
    status: "completed",
    answer_status: role === "assistant" ? "grounded" : null,
    citations: [],
    created_at:
      role === "user" ? "2026-10-28T10:01:00Z" : "2026-10-28T10:01:01Z",
    error_code: null,
    ...overrides,
  };
}
function fixture() {
  const methods = {
    messages: vi.fn().mockResolvedValue({ items: [], next_cursor: null }),
    ask: vi.fn(),
  };
  return { methods, api: methods as unknown as ApiClient };
}
it("navigates to the actual cited page ID and 1-based page number", async () => {
  const { methods, api } = fixture();
  const onCitation = vi.fn();
  const citation = {
    id: "citation",
    document_id: "doc",
    page_id: "page-3",
    page_number: 3,
    rank: 1,
    index_version: "index",
  };
  methods.ask.mockResolvedValue({
    user_message: message("user"),
    assistant_message: message("assistant", { citations: [citation] }),
  });
  render(
    <ChatPanel
      api={api}
      conversation={conversation}
      documents={[]}
      onCitation={onCitation}
      onUnauthorized={vi.fn()}
    />,
  );
  await screen.findByText("Start with a question.");
  await userEvent.type(
    screen.getByLabelText("Ask about your documents"),
    "Explain this",
  );
  await userEvent.click(screen.getByRole("button", { name: "Send question" }));
  await userEvent.click(
    await screen.findByRole("button", { name: "Open source document, page 3" }),
  );
  expect(onCitation).toHaveBeenCalledWith(citation);
  expect(methods.ask.mock.calls[0][0]).toBe("conversation");
});
it("recovers uncertain requests with the same key and explicit failed retries with a new key", async () => {
  const { methods, api } = fixture();
  methods.ask
    .mockRejectedValueOnce(
      new ApiError(0, "network_error", "Connection interrupted"),
    )
    .mockResolvedValueOnce({
      user_message: message("user"),
      assistant_message: message("assistant", {
        status: "failed",
        content: null,
      }),
    })
    .mockResolvedValueOnce({
      user_message: message("user"),
      assistant_message: message("assistant"),
    });
  render(
    <ChatPanel
      api={api}
      conversation={conversation}
      documents={[]}
      onCitation={vi.fn()}
      onUnauthorized={vi.fn()}
    />,
  );
  await screen.findByText("Start with a question.");
  await userEvent.type(
    screen.getByLabelText("Ask about your documents"),
    "Explain this",
  );
  await userEvent.click(screen.getByRole("button", { name: "Send question" }));
  await userEvent.click(
    await screen.findByRole("button", { name: "Recover request outcome" }),
  );
  expect(methods.ask.mock.calls[0][2]).toBe(methods.ask.mock.calls[1][2]);
  await userEvent.click(
    await screen.findByRole("button", { name: "Try a new attempt" }),
  );
  await screen.findByText("The page shows a rotation.");
  expect(methods.ask.mock.calls[2][2]).not.toBe(methods.ask.mock.calls[1][2]);
  expect(screen.getByLabelText("Ask about your documents")).toHaveValue("");
});
it("blocks questions after source scope invalidation and while IME composition is active", async () => {
  const { methods, api } = fixture();
  const props = {
    api,
    conversation,
    documents: [],
    onCitation: vi.fn(),
    onUnauthorized: vi.fn(),
  };
  const view = render(<ChatPanel {...props} />);
  await screen.findByText("Start with a question.");
  const input = screen.getByLabelText("Ask about your documents");
  fireEvent.change(input, { target: { value: "question" } });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(methods.ask).not.toHaveBeenCalled();
  view.rerender(
    <ChatPanel
      {...props}
      conversation={{ ...conversation, scope_available: false }}
    />,
  );
  expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
  expect(input).toBeDisabled();
});
it("never executes raw HTML or loads provider-injected remote images", async () => {
  const { methods, api } = fixture();
  methods.messages.mockResolvedValue({
    items: [
      message("assistant", {
        content:
          "<script>alert(1)</script>\n\n![tracking](https://attacker.invalid/pixel)\n\n[suspicious](javascript:alert(1))",
      }),
    ],
    next_cursor: null,
  });
  const view = render(
    <ChatPanel
      api={api}
      conversation={conversation}
      documents={[]}
      onCitation={vi.fn()}
      onUnauthorized={vi.fn()}
    />,
  );
  await screen.findByText("[Image: tracking]");
  expect(view.container.querySelector("script")).toBeNull();
  expect(view.container.querySelector("img")).toBeNull();
  expect(screen.getByText("suspicious")).not.toHaveAttribute(
    "href",
    "javascript:alert(1)",
  );
});
it.each([
  [404, "not_found"],
  [409, "scope_unavailable"],
])(
  "blocks deleted-source replay %s without offering a duplicate turn",
  async (status, code) => {
    const { methods, api } = fixture();
    methods.ask.mockRejectedValue(
      new ApiError(status, code, "This source is unavailable."),
    );
    render(
      <ChatPanel
        api={api}
        conversation={conversation}
        documents={[]}
        onCitation={vi.fn()}
        onUnauthorized={vi.fn()}
      />,
    );
    await screen.findByText("Start with a question.");
    await userEvent.type(
      screen.getByLabelText("Ask about your documents"),
      "Explain this",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Send question" }),
    );
    await screen.findByText(/A source in this conversation is unavailable/);
    expect(
      screen.getByRole("button", { name: "Send question" }),
    ).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: "Recover request outcome" }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Try a new attempt" }),
    ).toBeNull();
    expect(methods.ask).toHaveBeenCalledTimes(1);
  },
);
