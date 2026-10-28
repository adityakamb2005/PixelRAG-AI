import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import type { SupabaseClient, User } from "@supabase/supabase-js";
import { Workspace } from "@/components/workspace";
import {
  ApiClient,
  type DocumentRecord,
  type Conversation,
} from "@/lib/api/client";
vi.mock("@/components/pdf-viewer", () => ({
  PdfViewer: () => <div>Isolated PDF viewer unit fixture</div>,
}));
vi.mock("@/components/chat-panel", () => ({
  ChatPanel: ({ conversation }: { conversation: Conversation }) => (
    <div>Conversation scope: {conversation.document_ids.join(",")}</div>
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
beforeEach(() => {
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches: false }));
  vi.spyOn(ApiClient.prototype, "documents").mockResolvedValue({
    items: [doc],
    next_cursor: null,
  });
  vi.spyOn(ApiClient.prototype, "conversations").mockResolvedValue({
    items: [],
    next_cursor: null,
  });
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
