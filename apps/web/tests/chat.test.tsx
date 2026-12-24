import { act, fireEvent, render, screen } from "@testing-library/react";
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

function historyPosition(top: number) {
  const history = screen.getByLabelText("Message history");
  Object.defineProperties(history, {
    scrollHeight: { configurable: true, value: 1000 },
    clientHeight: { configurable: true, value: 300 },
    scrollTop: { configurable: true, writable: true, value: top },
  });
  fireEvent.scroll(history);
  return history;
}

it.each(["button", "scroll"])("preserves reading position and exposes a new-answer affordance until dismissed by %s", async (action) => {
  const { methods, api } = fixture();
  let finish!: (value: unknown) => void;
  methods.ask.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  render(<ChatPanel api={api} conversation={conversation} documents={[]} onCitation={vi.fn()} onUnauthorized={vi.fn()} />);
  await screen.findByText("Start with a question.");
  await userEvent.type(screen.getByLabelText("Ask about your documents"), "Explain");
  const beforeSend = action === "button" ? historyPosition(100) : null;
  await userEvent.click(screen.getByRole("button", { name: "Send question" }));
  const history = beforeSend ?? historyPosition(100);
  expect(history.scrollTop).toBe(100);
  const focused = document.activeElement;
  await act(async () => { finish({ user_message: message("user"), assistant_message: message("assistant") }); });
  const notice = await screen.findByRole("button", { name: "Show new messages" });
  expect(history.scrollTop).toBe(100);
  expect(document.activeElement).toBe(focused);
  if (action === "button") {
    await userEvent.click(notice);
    expect(history.scrollTop).toBe(1000);
    expect(history).toHaveFocus();
  } else {
    history.scrollTop = 700;
    fireEvent.scroll(history);
  }
  expect(screen.queryByRole("button", { name: "Show new messages" })).not.toBeInTheDocument();
});

it("follows new answers only when already near the end of the history", async () => {
  const { methods, api } = fixture();
  methods.ask.mockResolvedValue({ user_message: message("user"), assistant_message: message("assistant") });
  render(<ChatPanel api={api} conversation={conversation} documents={[]} onCitation={vi.fn()} onUnauthorized={vi.fn()} />);
  await screen.findByText("Start with a question.");
  const history = historyPosition(700);
  await userEvent.type(screen.getByLabelText("Ask about your documents"), "Explain");
  await userEvent.click(screen.getByRole("button", { name: "Send question" }));
  await screen.findByText("The page shows a rotation.");
  expect(history.scrollTop).toBe(1000);
  expect(screen.queryByRole("button", { name: "Show new messages" })).not.toBeInTheDocument();
});

it("does not report explicitly loaded history as a newly arrived answer", async () => {
  const { methods, api } = fixture();
  methods.messages.mockResolvedValueOnce({ items: [message("assistant")], next_cursor: "older-page" })
    .mockResolvedValueOnce({ items: [message("assistant", { id: "older", content: "Earlier answer." })], next_cursor: null });
  render(<ChatPanel api={api} conversation={conversation} documents={[]} onCitation={vi.fn()} onUnauthorized={vi.fn()} />);
  await screen.findByText("The page shows a rotation.");
  const history = historyPosition(100);
  await userEvent.click(screen.getByRole("button", { name: "Load more messages" }));
  await screen.findByText("Earlier answer.");
  expect(history.scrollTop).toBe(100);
  expect(screen.queryByRole("button", { name: "Show new messages" })).not.toBeInTheDocument();
});

it("keeps the newest citation available while paging through older turns and merges the persisted copy once", async () => {
  const { methods, api } = fixture();
  const onCitation = vi.fn();
  const citation = { id: "citation", document_id: "doc", page_id: "page-id", page_number: 7, rank: 1, index_version: "version" };
  const question = message("user", { content: "Newest question" });
  const answer = message("assistant", { content: "Newest answer", citations: [citation] });
  methods.messages
    .mockResolvedValueOnce({ items: [message("user", { id: "first", content: "First question" })], next_cursor: "middle" })
    .mockResolvedValueOnce({ items: [message("assistant", { id: "middle", content: "Middle answer" })], next_cursor: "latest" })
    .mockResolvedValueOnce({ items: [question, answer], next_cursor: null });
  methods.ask.mockResolvedValue({ user_message: question, assistant_message: answer });
  render(<ChatPanel api={api} conversation={conversation} documents={[]} onCitation={onCitation} onUnauthorized={vi.fn()} />);
  await screen.findByText("First question");
  await userEvent.type(screen.getByLabelText("Ask about your documents"), "Newest question");
  await userEvent.click(screen.getByRole("button", { name: "Send question" }));
  await screen.findByText("Newest answer");
  await userEvent.click(screen.getByRole("button", { name: "Load more messages" }));
  const middle = await screen.findByText("Middle answer");
  const newest = screen.getByText("Newest answer");
  expect(middle.compareDocumentPosition(newest) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const source = () => screen.getByRole("button", { name: "Open source document, page 7" });
  await userEvent.click(source());
  await userEvent.click(screen.getByRole("button", { name: "Load more messages" }));
  expect(screen.getAllByText("Newest answer")).toHaveLength(1);
  await userEvent.click(source());
  expect(onCitation.mock.calls).toEqual([[citation], [citation]]);
});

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

it("reloads failed persisted history before allowing another question", async () => {
  const { methods, api } = fixture();
  methods.messages.mockRejectedValueOnce(new ApiError(503, "unavailable", "Temporary outage"));
  render(<ChatPanel api={api} conversation={conversation} documents={[]} onCitation={vi.fn()} onUnauthorized={vi.fn()} />);
  await screen.findByRole("button", { name: "Reload conversation" });
  expect(screen.getByLabelText("Ask about your documents")).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "Reload conversation" }));
  await screen.findByText("Start with a question.");
  expect(methods.messages).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Ask about your documents")).toBeEnabled();
});

it("preserves loaded history pages and polls a pending message beyond the first page", async () => {
  vi.useFakeTimers();
  try {
    const { methods, api } = fixture();
    const first = message("user", { content: "First history page" });
    const pending = message("assistant", { id: "later-page-answer", status: "pending", content: null });
    const completed = { ...pending, status: "completed", content: "Later page answer completed" };
    methods.messages
      .mockResolvedValueOnce({ items: [first], next_cursor: "later" })
      .mockResolvedValueOnce({ items: [pending], next_cursor: null })
      .mockResolvedValueOnce({ items: [first], next_cursor: "later" })
      .mockResolvedValueOnce({ items: [completed], next_cursor: null });
    await act(async () => {
      render(<ChatPanel api={api} conversation={conversation} documents={[]} onCitation={vi.fn()} onUnauthorized={vi.fn()} />);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load more messages" }));
    });
    expect(screen.getByText("Preparing your answer…")).toBeInTheDocument();
    const history = historyPosition(100);
    await act(async () => { await vi.advanceTimersByTimeAsync(3500); });
    expect(screen.getByText("First history page")).toBeInTheDocument();
    expect(screen.getByText("Later page answer completed")).toBeInTheDocument();
    expect(screen.queryByText("Preparing your answer…")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load more messages" })).not.toBeInTheDocument();
    expect(methods.messages.mock.calls.filter(([, cursor]) => cursor === "later")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Show new messages" })).toBeInTheDocument();
    expect(history.scrollTop).toBe(100);
  } finally {
    vi.useRealTimers();
  }
});
