import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import type { SupabaseClient, User } from "@supabase/supabase-js";
import { Workspace } from "@/components/workspace";
import {
  ApiClient,
  ApiError,
  type DocumentRecord,
  type Conversation,
} from "@/lib/api/client";
vi.mock("@/components/pdf-viewer", () => ({
  PdfViewer: ({ target }: { target: { documentId: string } | null }) => (
    <div>{target ? `Isolated source: ${target.documentId}` : "No source selected"}</div>
  ),
}));
vi.mock("@/components/chat-panel", () => ({
  ChatPanel: ({ conversation }: { conversation: Conversation }) => (
    <><div>Conversation scope: {conversation.document_ids.join(",")}</div><p>{conversation.scope_available ? "Scope available" : "Scope unavailable"}</p></>
  ),
}));
const doc: DocumentRecord = {
  id: "doc",
  title: "Handwritten AVL notes",
  filename: "avl.pdf",
  status: "ready",
  page_count: 4,
  created_at: "2026-10-28T10:00:00Z",
  updated_at: "2026-10-28T10:00:00Z",
  error_code: null,
};
const config = {
  supabaseUrl: "https://project.supabase.co",
  supabaseKey: "public-test",
  apiUrl: "https://api.example.com",
  appUrl: "http://localhost:3000",
};
const auth = {
  auth: {
    getSession: vi.fn(),
    signOut: vi.fn().mockResolvedValue({ error: null }),
  },
} as unknown as SupabaseClient;
let desktop = true;
const viewportListeners = new Set<() => void>();
function setDesktop(value: boolean) {
  desktop = value;
  for (const listener of viewportListeners) listener();
}
beforeEach(() => {
  window.history.replaceState(null, "", "/");
  desktop = true;
  viewportListeners.clear();
  localStorage.removeItem("pixelrag-pane-widths");
  vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
    get matches() { return query === "(min-width: 1280px)" && desktop; },
    addEventListener: (_: string, listener: () => void) => viewportListeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => viewportListeners.delete(listener),
  })));
  vi.spyOn(ApiClient.prototype, "documents").mockResolvedValue({
    items: [doc],
    next_cursor: null,
  });
  vi.spyOn(ApiClient.prototype, "conversations").mockResolvedValue({
    items: [],
    next_cursor: null,
  });
});

const restoredId = "12dd4c1f-5c15-4842-b083-a0183a0fe346";
const restoredChat: Conversation = {
  id: restoredId, title: "Restored conversation", document_ids: ["doc"], scope_available: true,
  created_at: doc.created_at, updated_at: doc.updated_at,
};

function workspace() {
  return render(<Workspace auth={auth} config={config} user={{ id: "user" } as User} onSignedOut={vi.fn()} />);
}

it("keeps theme controls and the library usable when theme preferences cannot be read or saved", async () => {
  const read = Storage.prototype.getItem;
  const write = Storage.prototype.setItem;
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, name) {
    if (name === "pixelrag-theme") throw new DOMException("Storage unavailable");
    return read.call(this, name);
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, name, value) {
    if (name === "pixelrag-theme") throw new DOMException("Storage unavailable");
    write.call(this, name, value);
  });
  workspace();
  expect(await screen.findByText(doc.title)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Use dark theme" }));
  expect(document.documentElement).toHaveClass("dark");
  await userEvent.click(screen.getByRole("button", { name: "Use light theme" }));
  expect(document.documentElement).not.toHaveClass("dark");
});

it("opens a narrow library Sheet with trapped keyboard focus and Escape restoration", async () => {
  desktop = false;
  workspace();
  const trigger = screen.getByRole("button", { name: "Library" });
  expect(screen.queryByRole("complementary", { name: "Document library" })).not.toBeInTheDocument();
  await userEvent.click(trigger);
  const sheet = await screen.findByRole("dialog", { name: "Document library" });
  await waitFor(() => expect(sheet).toContainElement(document.activeElement as HTMLElement));
  within(sheet).getByRole("button", { name: "Close library" }).focus();
  await userEvent.tab();
  expect(sheet).toContainElement(document.activeElement as HTMLElement);
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  await waitFor(() => expect(trigger).toHaveFocus());
});

it("closes the library Sheet on document selection without losing the selected source", async () => {
  desktop = false;
  workspace();
  await userEvent.click(screen.getByRole("button", { name: "Open your library" }));
  const sheet = await screen.findByRole("dialog", { name: "Document library" });
  await userEvent.click(await within(sheet).findByText(doc.title));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Sources" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByText("Isolated source: doc")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Library" }));
  await userEvent.click(await screen.findByRole("button", { name: "Close library" }));
  expect(screen.getByText("Isolated source: doc")).toBeInTheDocument();
});

it("preserves ready-document scope selection across Sheet close and reopen", async () => {
  desktop = false;
  workspace();
  await userEvent.click(screen.getByRole("button", { name: "Library" }));
  await userEvent.click(await screen.findByLabelText(`Include ${doc.title} in new chat`));
  await userEvent.click(screen.getByRole("button", { name: "Close library" }));
  await userEvent.click(screen.getByRole("button", { name: "Library" }));
  expect(await screen.findByLabelText(`Include ${doc.title} in new chat`)).toBeChecked();
  expect(screen.getByRole("button", { name: /^New conversation/ })).toBeEnabled();
});

it("closes the Sheet when desktop panes appear and transfers focus to the library", async () => {
  desktop = false;
  workspace();
  await userEvent.click(screen.getByRole("button", { name: "Library" }));
  await screen.findByRole("dialog", { name: "Document library" });
  await act(async () => setDesktop(true));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("complementary", { name: "Document library" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Refresh library" })).toHaveFocus());
  await act(async () => setDesktop(false));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("uses tabbed navigation when the available container cannot fit all minimum panes", async () => {
  let resize!: ResizeObserverCallback;
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: ResizeObserverCallback) { resize = callback; }
    observe() {}
    disconnect() {}
  });
  workspace();
  expect(screen.getAllByRole("separator")).toHaveLength(2);
  await act(async () => resize([{ contentRect: { width: 900 } } as ResizeObserverEntry], {} as ResizeObserver));
  expect(screen.queryByRole("separator")).not.toBeInTheDocument();
  expect(screen.queryByRole("complementary", { name: "Document library" })).not.toBeInTheDocument();
  const trigger = screen.getByRole("button", { name: "Library" });
  await userEvent.click(trigger);
  expect(await screen.findByRole("dialog", { name: "Document library" })).toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(trigger).toHaveFocus());
});

it("restores an authorized conversation outside the first list page after reload", async () => {
  window.history.replaceState(null, "", `/?view=notes&conversation=${restoredId}#sources`);
  const get = vi.spyOn(ApiClient.prototype, "conversation").mockResolvedValue(restoredChat);
  render(<Workspace auth={auth} config={config} user={{ id: "user" } as User} onSignedOut={vi.fn()} />);
  await screen.findByText("Conversation scope: doc");
  expect(get).toHaveBeenCalledWith(restoredId);
  expect(window.location.search).toContain("view=notes");
  expect(window.location.search).toContain(`conversation=${restoredId}`);
  expect(window.location.hash).toBe("#sources");
});

it("rejects unavailable or foreign conversation restoration without cached content", async () => {
  window.history.replaceState(null, "", `/?view=notes&conversation=${restoredId}#sources`);
  vi.spyOn(ApiClient.prototype, "conversation").mockRejectedValue(new ApiError(404, "not_found", "Unavailable"));
  render(<Workspace auth={auth} config={config} user={{ id: "other-user" } as User} onSignedOut={vi.fn()} />);
  await screen.findByText("This conversation is unavailable. Choose another conversation.");
  expect(screen.queryByText("Conversation scope: doc")).not.toBeInTheDocument();
  expect(window.location.search).toBe("?view=notes");
  expect(window.location.hash).toBe("#sources");
});

it("does not send malformed conversation identifiers to the API", async () => {
  window.history.replaceState(null, "", "/?conversation=malformed&view=notes#sources");
  const get = vi.spyOn(ApiClient.prototype, "conversation");
  render(<Workspace auth={auth} config={config} user={{ id: "user" } as User} onSignedOut={vi.fn()} />);
  await screen.findByText("Handwritten AVL notes");
  expect(get).not.toHaveBeenCalled();
  expect(window.location.search).toBe("?view=notes");
});

it("refreshes active scope even when that conversation is beyond the first list page", async () => {
  window.history.replaceState(null, "", `/?conversation=${restoredId}`);
  const get = vi.spyOn(ApiClient.prototype, "conversation")
    .mockResolvedValueOnce(restoredChat).mockResolvedValueOnce({ ...restoredChat, scope_available: false });
  render(<Workspace auth={auth} config={config} user={{ id: "user" } as User} onSignedOut={vi.fn()} />);
  await screen.findByText("Scope available");
  await userEvent.click(screen.getByRole("button", { name: "Refresh library" }));
  await screen.findByText("Scope unavailable");
  expect(get).toHaveBeenCalledTimes(2);
});

it("clears a source from another document when selecting a conversation", async () => {
  vi.spyOn(ApiClient.prototype, "conversations").mockResolvedValue({ items: [{ ...restoredChat, document_ids: ["different"] }], next_cursor: null });
  render(<Workspace auth={auth} config={config} user={{ id: "user" } as User} onSignedOut={vi.fn()} />);
  await userEvent.click(await screen.findByText("Handwritten AVL notes"));
  await screen.findByText("Isolated source: doc");
  await userEvent.click(screen.getByRole("button", { name: "Chats" }));
  await userEvent.click(screen.getByRole("button", { name: "Restored conversation" }));
  await screen.findByText("No source selected");
  expect(window.location.search).toContain(`conversation=${restoredId}`);
});

it("offers local reauthentication after a library session failure", async () => {
  const signedOut = vi.fn();
  vi.spyOn(ApiClient.prototype, "documents").mockRejectedValue(new ApiError(401, "unauthenticated", "Your session expired. Sign in again."));
  render(<Workspace auth={auth} config={config} user={{ id: "user" } as User} onSignedOut={signedOut} />);
  await userEvent.click(await screen.findByRole("button", { name: "Sign in again" }));
  await waitFor(() => expect(signedOut).toHaveBeenCalled());
  expect(auth.auth.signOut).toHaveBeenCalledWith({ scope: "local" });
});
it("creates conversations only from explicitly selected ready documents", async () => {
  const create = vi
    .spyOn(ApiClient.prototype, "createConversation")
    .mockResolvedValue({
      id: "chat",
      title: "New conversation",
      document_ids: ["doc"],
      scope_available: true,
      created_at: doc.created_at,
      updated_at: doc.updated_at,
    });
  render(
    <Workspace
      auth={auth}
      config={config}
      user={{ id: "user", email: "user@example.com" } as User}
      onSignedOut={vi.fn()}
    />,
  );
  const newConversation = screen.getByRole("button", {
    name: "New conversation",
  });
  expect(newConversation).toBeDisabled();
  await userEvent.click(
    await screen.findByLabelText("Include Handwritten AVL notes in new chat"),
  );
  await userEvent.click(newConversation);
  expect(create).toHaveBeenCalledWith(["doc"]);
  expect(
    await screen.findByText("Conversation scope: doc"),
  ).toBeInTheDocument();
});
it("uploads a real File with idempotency and shows queued state without fake percentage", async () => {
  const upload = vi.spyOn(ApiClient.prototype, "upload").mockResolvedValue({
    document: {
      ...doc,
      id: "uploaded",
      title: "new.pdf",
      status: "queued",
      page_count: null,
    },
    job: {
      id: "job",
      document_id: "uploaded",
      kind: "ingest",
      status: "queued",
      attempt: 0,
      created_at: doc.created_at,
      updated_at: doc.updated_at,
      error_code: null,
    },
  });
  render(
    <Workspace
      auth={auth}
      config={config}
      user={{ id: "user" } as User}
      onSignedOut={vi.fn()}
    />,
  );
  await screen.findByText("Handwritten AVL notes");
  const file = new File(["%PDF-1.7 fixture-only"], "new.pdf", {
    type: "application/pdf",
  });
  await userEvent.upload(screen.getByLabelText("Choose PDF to upload"), file);
  await screen.findByText("new.pdf");
  expect(upload.mock.calls[0][0]).toBe(file);
  expect(upload.mock.calls[0][1]).toMatch(/^[0-9a-f-]{36}$/);
  expect(screen.getByText("Queued")).toBeInTheDocument();
  expect(screen.queryByRole("progressbar")).toBeNull();
});
it("clears the source selection and invalidates scope on document deletion", async () => {
  const remove = vi
    .spyOn(ApiClient.prototype, "deleteDocument")
    .mockResolvedValue({ ...doc, status: "deleting" });
  render(
    <Workspace
      auth={auth}
      config={config}
      user={{ id: "user" } as User}
      onSignedOut={vi.fn()}
    />,
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "Delete Handwritten AVL notes" }),
  );
  await userEvent.click(screen.getByRole("button", { name: /^Delete$/ }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith("doc"));
  expect(await screen.findByText("Deleting · 4 pages")).toBeInTheDocument();
  expect(
    screen.getByLabelText("Include Handwritten AVL notes in new chat"),
  ).toBeDisabled();
});
