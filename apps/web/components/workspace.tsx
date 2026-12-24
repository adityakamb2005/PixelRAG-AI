"use client";
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { flushSync } from "react-dom";
import type { SupabaseClient, User } from "@supabase/supabase-js";
import {
  ArrowUpRight,
  Check,
  FileText,
  FolderOpen,
  Library,
  Loader2,
  LogOut,
  MessageSquare,
  Moon,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Sun,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Brand } from "@/components/brand";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ApiClient,
  ApiError,
  errorMessage,
  isAbort,
  validatePdf,
  type Citation,
  type Conversation,
  type DocumentRecord,
  type Job,
} from "@/lib/api/client";
import type { PublicConfig } from "@/lib/config";
import { cn } from "@/lib/utils";
import { rememberConversation, rememberedConversation } from "@/lib/conversation-location";
import { ChatPanel } from "@/components/chat-panel";
import { PdfViewer } from "@/components/pdf-viewer";
import { PaneSeparator, useWorkspaceWidths } from "@/components/workspace-resize";
import { Sheet, SheetContent, SheetDescription, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { useDesktopWorkspace } from "@/lib/use-desktop-workspace";
type Pane = "chat" | "sources";
const skipLinks: ReadonlyArray<{ pane: Pane; label: string }> = [
  { pane: "chat", label: "Skip to conversation" },
  { pane: "sources", label: "Skip to sources" },
];
type Edit = {
  kind: "document" | "conversation";
  mode: "rename" | "delete";
  id: string;
  title: string;
};
export type SourceTarget = {
  documentId: string;
  page: number;
  pageId?: string;
  citationId?: string;
};
const statusLabels: Record<DocumentRecord["status"], string> = {
  upload_pending: "Uploading",
  queued: "Queued",
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
  deleting: "Deleting",
};
export function Workspace({
  auth,
  config,
  user,
  onSignedOut,
}: {
  auth: SupabaseClient;
  config: PublicConfig;
  user: User;
  onSignedOut: () => void;
}) {
  const api = useMemo(
    () =>
      new ApiClient(config.apiUrl, async () => {
        const { data } = await auth.auth.getSession();
        if (!data.session || data.session.user.id !== user.id)
          throw new ApiError(
            401,
            "unauthenticated",
            "Your session expired. Sign in again.",
          );
        return data.session.access_token;
      }),
    [auth, config.apiUrl, user.id],
  );
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [docCursor, setDocCursor] = useState<string | null>(null);
  const [convCursor, setConvCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [jobs, setJobs] = useState<Record<string, Job>>({});
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [active, setActive] = useState<Conversation | null>(null);
  const [target, setTarget] = useState<SourceTarget | null>(null);
  const [pane, setPane] = useState<Pane>("chat");
  const [libraryOpen, setLibraryOpen] = useState(false);
  const closeLibrary = useCallback(() => setLibraryOpen(false), []);
  const layoutContainer = useRef<HTMLDivElement>(null);
  const widths = useWorkspaceWidths(layoutContainer, closeLibrary);
  const desktop = useDesktopWorkspace(closeLibrary) && widths.fits;
  const [search, setSearch] = useState("");
  const [libraryTab, setLibraryTab] = useState<"documents" | "conversations">(
    "documents",
  );
  const [edit, setEdit] = useState<Edit | null>(null);
  const [title, setTitle] = useState("");
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [uploadFailure, setUploadFailure] = useState<{
    file: File;
    key: string;
  } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const libraryFocusRef = useRef<HTMLButtonElement>(null);
  const documentsRef = useRef(documents);
  useEffect(() => {
    documentsRef.current = documents;
  }, [documents]);
  const mounted = useRef(true);
  const activeRef = useRef(active);
  const selectionVersion = useRef(0);
  useEffect(() => { activeRef.current = active; }, [active]);
  const selectedDocument = documents.find(
    (doc) => doc.id === target?.documentId,
  );
  useEffect(() => {
    let next: "light" | "dark" = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    try {
      const stored = localStorage.getItem("pixelrag-theme");
      if (stored === "light" || stored === "dark") next = stored;
    } catch { /* The system preference still applies when storage is unavailable. */ }
    // Browser preference hydration must follow the server's initial light render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setTheme(next);
    document.documentElement.classList.toggle("dark", next === "dark");
  }, []);
  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.classList.toggle("dark", next === "dark");
    try { localStorage.setItem("pixelrag-theme", next); }
    catch { /* Keep the theme active for this workspace session. */ }
  }
  const resolveConversation = useCallback(async (items: Conversation[], id: string | null) => {
    if (!id) return null;
    const listed = items.find((item) => item.id === id);
    if (listed) return listed;
    try {
      return await api.conversation(id);
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return null;
      throw err;
    }
  }, [api]);
  const refresh = useCallback(async () => {
    const version = selectionVersion.current;
    const requested = activeRef.current?.id ?? rememberedConversation();
    const [docs, chats] = await Promise.all([
      api.documents(),
      api.conversations(),
    ]);
    const current = await resolveConversation(chats.items, requested);
    if (!mounted.current) return;
    setDocuments(docs.items);
    setDocCursor(docs.next_cursor);
    const retained = version === selectionVersion.current ? current : activeRef.current;
    setConversations(retained && !chats.items.some((item) => item.id === retained.id)
      ? [retained, ...chats.items] : chats.items);
    setConvCursor(chats.next_cursor);
    if (version === selectionVersion.current) {
      activeRef.current = current;
      setActive(current);
      if (requested) {
        rememberConversation(current?.id ?? null);
        if (!current) setError("This conversation is unavailable. Choose another conversation.");
        setTarget((old) => current?.scope_available && old && current.document_ids.includes(old.documentId) ? old : null);
      }
    }
    setSelectedIds((ids) =>
      ids.filter((id) =>
        docs.items.some((doc) => doc.id === id && doc.status === "ready"),
      ),
    );
  }, [api, resolveConversation]);
  useEffect(() => {
    mounted.current = true;
    api.activate();
    refresh()
      .catch((err) => {
        if (!isAbort(err) && mounted.current) setError(errorMessage(err));
      })
      .finally(() => {
        if (mounted.current) setLoading(false);
      });
    return () => {
      mounted.current = false;
      api.cancel();
    };
  }, [api, refresh]);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function tick() {
      const pending = documentsRef.current.filter((doc) =>
        ["upload_pending", "queued", "processing", "deleting"].includes(
          doc.status,
        ),
      );
      try {
        await Promise.all(
          pending.map(async (doc) => {
            try {
              const [current, job] = await Promise.all([
                api.document(doc.id),
                api.job(doc.id),
              ]);
              if (!stopped) {
                setDocuments((items) =>
                  items.map((item) => (item.id === doc.id ? current : item)),
                );
                setJobs((values) => ({ ...values, [doc.id]: job }));
              }
            } catch (err) {
              if (
                err instanceof ApiError &&
                err.status === 404 &&
                doc.status === "deleting"
              ) {
                if (!stopped)
                  setDocuments((items) =>
                    items.filter((item) => item.id !== doc.id),
                  );
              } else throw err;
            }
          }),
        );
        if (!stopped && pending.length) {
          const version = selectionVersion.current;
          const requested = activeRef.current?.id ?? null;
          const chats = await api.conversations();
          const current = await resolveConversation(chats.items, requested);
          if (!stopped) {
            const retained = version === selectionVersion.current ? current : activeRef.current;
            setConversations(retained && !chats.items.some((item) => item.id === retained.id)
              ? [retained, ...chats.items] : chats.items);
            if (version === selectionVersion.current) {
              activeRef.current = current;
              setActive(current);
              if (requested && !current) rememberConversation(null);
              if (requested && !current?.scope_available) setTarget(null);
            }
          }
        }
      } catch (err) {
        if (!stopped && !isAbort(err)) setError(errorMessage(err));
      }
      if (!stopped) timer = setTimeout(tick, 3500);
    }
    timer = setTimeout(tick, 2500);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [api, resolveConversation]);
  function selectConversation(chat: Conversation | null) {
    selectionVersion.current++;
    activeRef.current = chat;
    setActive(chat);
    rememberConversation(chat?.id ?? null);
    setTarget((old) => chat?.scope_available && old && chat.document_ids.includes(old.documentId) ? old : null);
    setPane("chat");
    closeLibrary();
  }
  async function action(label: string, task: () => Promise<void>) {
    if (busy) return;
    setBusy(label);
    setError("");
    try {
      await task();
    } catch (err) {
      if (!isAbort(err) && mounted.current) setError(errorMessage(err));
    } finally {
      if (mounted.current) setBusy("");
    }
  }
  async function upload(file: File, key = crypto.randomUUID()) {
    const invalid = validatePdf(file);
    if (invalid) {
      setError(invalid);
      return;
    }
    await action("upload", async () => {
      try {
        const result = await api.upload(file, key);
        if (!mounted.current) return;
        setUploadFailure(null);
        setDocuments((items) => [
          result.document,
          ...items.filter((item) => item.id !== result.document.id),
        ]);
        setJobs((values) => ({ ...values, [result.document.id]: result.job }));
        setLibraryTab("documents");
      } catch (err) {
        if (mounted.current) setUploadFailure({ file, key });
        throw err;
      } finally {
        if (fileRef.current) fileRef.current.value = "";
      }
    });
  }
  function toggleDocument(id: string) {
    setSelectedIds((ids) =>
      ids.includes(id)
        ? ids.filter((item) => item !== id)
        : ids.length < 10
          ? [...ids, id]
          : ids,
    );
  }
  async function createChat() {
    await action("create", async () => {
      const chat = await api.createConversation(selectedIds);
      if (!mounted.current) return;
      setConversations((items) => [chat, ...items]);
      selectConversation(chat);
    });
  }
  function openSource(citation: Citation) {
    setTarget({
      documentId: citation.document_id,
      page: citation.page_number,
      pageId: citation.page_id,
      citationId: citation.id,
    });
    setPane("sources");
  }
  function openEdit(value: Edit) {
    setEdit(value);
    setTitle(value.title);
  }
  async function saveEdit(event: React.FormEvent) {
    event.preventDefault();
    if (!edit) return;
    await action("edit", async () => {
      if (edit.mode === "rename") {
        if (edit.kind === "document") {
          const doc = await api.renameDocument(edit.id, title.trim());
          setDocuments((items) =>
            items.map((item) => (item.id === doc.id ? doc : item)),
          );
        } else {
          const chat = await api.renameConversation(edit.id, title.trim());
          setConversations((items) =>
            items.map((item) => (item.id === chat.id ? chat : item)),
          );
          setActive((old) => (old?.id === chat.id ? chat : old));
        }
      } else if (edit.kind === "document") {
        const doc = await api.deleteDocument(edit.id);
        setDocuments((items) =>
          items.map((item) => (item.id === doc.id ? doc : item)),
        );
        setSelectedIds((ids) => ids.filter((id) => id !== doc.id));
        if (target?.documentId === doc.id) setTarget(null);
        setActive((old) =>
          old?.document_ids.includes(doc.id)
            ? { ...old, scope_available: false }
            : old,
        );
        setConversations((items) =>
          items.map((item) =>
            item.document_ids.includes(doc.id)
              ? { ...item, scope_available: false }
              : item,
          ),
        );
      } else {
        await api.deleteConversation(edit.id);
        setConversations((items) =>
          items.filter((item) => item.id !== edit.id),
        );
        if (active?.id === edit.id) selectConversation(null);
      }
      setEdit(null);
    });
  }
  async function signOut() {
    await action("logout", async () => {
      const result = await auth.auth.signOut();
      if (result.error) throw result.error;
      api.cancel();
      rememberConversation(null);
      onSignedOut();
    });
  }
  function reauthenticate() {
    api.cancel();
    rememberConversation(null);
    void auth.auth.signOut({ scope: "local" }).finally(onSignedOut);
  }
  const filteredDocuments = documents.filter((doc) =>
    `${doc.title} ${doc.filename}`.toLowerCase().includes(search.toLowerCase()),
  );
  const filteredConversations = conversations.filter((chat) =>
    chat.title.toLowerCase().includes(search.toLowerCase()),
  );
  const libraryContent = (
    <>
          <div className="border-b p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-[.12em] text-muted-foreground">
                Your workspace
              </h2>
              <Button
                ref={libraryFocusRef}
                variant="ghost"
                size="icon"
                className="size-7"
                onClick={() => action("refresh", refresh)}
                disabled={!!busy}
                aria-label="Refresh library"
              >
                <RefreshCw
                  className={cn(busy === "refresh" && "animate-spin")}
                />
              </Button>
            </div>
            <input
              ref={fileRef}
              type="file"
              accept="application/pdf,.pdf"
              className="sr-only"
              aria-label="Choose PDF to upload"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void upload(file);
              }}
            />
            <Button
              className="w-full"
              onClick={() => fileRef.current?.click()}
              disabled={!!busy}
            >
              {busy === "upload" ? (
                <Loader2 className="animate-spin" />
              ) : (
                <Upload />
              )}
              Upload PDF
            </Button>
            <p className="mt-2 text-center text-[11px] text-muted-foreground">
              PDFs & scanned notes · up to 50 MiB
            </p>
          </div>
          <div className="p-3">
            <div
              className="flex rounded-lg bg-muted p-1"
              role="group"
              aria-label="Library section"
            >
              <Button
                variant={libraryTab === "documents" ? "outline" : "ghost"}
                size="sm"
                className="h-8 flex-1 text-xs"
                onClick={() => setLibraryTab("documents")}
              >
                Documents
              </Button>
              <Button
                variant={libraryTab === "conversations" ? "outline" : "ghost"}
                size="sm"
                className="h-8 flex-1 text-xs"
                onClick={() => setLibraryTab("conversations")}
              >
                Chats
              </Button>
            </div>
            <div className="relative mt-3">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 size-3.5 text-muted-foreground" />
              <Input
                className="h-9 border-border bg-transparent pl-8 text-xs"
                aria-label="Search library"
                placeholder="Search your workspace"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-auto px-2 pb-4">
            {loading ? (
              <div role="status" className="space-y-3 p-3">
                <span className="sr-only">Loading library</span>
                {[1, 2, 3].map((n) => (
                  <div
                    key={n}
                    className="h-14 animate-pulse rounded-lg bg-muted"
                  />
                ))}
              </div>
            ) : libraryTab === "documents" ? (
              <>
                {filteredDocuments.length === 0 && (
                  <div className="px-4 py-10 text-center">
                    <FolderOpen className="mx-auto mb-3 size-7 text-muted-foreground/60" />
                    <p className="text-sm font-medium">
                      {search
                        ? "No matching documents"
                        : "Your library starts here"}
                    </p>
                    <p className="mt-2 text-xs leading-5 text-muted-foreground">
                      {search
                        ? "Try another name."
                        : "Upload a PDF to ask questions and explore its pages."}
                    </p>
                  </div>
                )}
                {filteredDocuments.map((doc) => (
                  <div
                    key={doc.id}
                    className={cn(
                      "group mb-1 rounded-lg px-2 py-2 transition-colors hover:bg-muted",
                      target?.documentId === doc.id && "bg-accent",
                    )}
                  >
                    <div className="flex items-start gap-2">
                      <input
                        aria-label={`Include ${doc.title} in new chat`}
                        type="checkbox"
                        className="mt-1 size-3.5 shrink-0 accent-[var(--primary)]"
                        checked={selectedIds.includes(doc.id)}
                        disabled={
                          doc.status !== "ready" ||
                          (!selectedIds.includes(doc.id) &&
                            selectedIds.length >= 10)
                        }
                        onChange={() => toggleDocument(doc.id)}
                      />
                      <button
                        className="min-w-0 flex-1 text-left"
                        onClick={() => {
                          setTarget({ documentId: doc.id, page: 1 });
                          setPane("sources");
                          closeLibrary();
                        }}
                      >
                        <span
                          className="block truncate text-[13px] font-medium"
                          title={doc.title}
                        >
                          {doc.title}
                        </span>
                        <span
                          className={cn(
                            "mt-1 flex items-center gap-1 text-[11px] text-muted-foreground",
                            doc.status === "failed" && "text-destructive",
                            doc.status === "ready" && "text-success",
                          )}
                        >
                          {doc.status === "ready" ? (
                            <Check className="size-3" />
                          ) : ["queued", "processing", "deleting"].includes(
                              doc.status,
                            ) ? (
                            <Loader2 className="size-3 animate-spin" />
                          ) : (
                            <FileText className="size-3" />
                          )}
                          {jobs[doc.id] && doc.status === "processing"
                            ? jobs[doc.id].status
                            : statusLabels[doc.status]}
                          {doc.page_count && ` · ${doc.page_count} pages`}
                        </span>
                      </button>
                    </div>
                    <div className="ml-5 mt-1 flex items-center gap-1">
                      {doc.status === "failed" && (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-1.5 text-[11px]"
                          onClick={() =>
                            action("retry", async () => {
                              const result = await api.retryDocument(doc.id);
                              setDocuments((items) =>
                                items.map((item) =>
                                  item.id === doc.id ? result.document : item,
                                ),
                              );
                              setJobs((values) => ({
                                ...values,
                                [doc.id]: result.job,
                              }));
                            })
                          }
                          disabled={!!busy}
                        >
                          <RefreshCw className="!size-3" />
                          Retry
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-7 text-muted-foreground"
                        aria-label={`Rename ${doc.title}`}
                        onClick={() =>
                          openEdit({
                            kind: "document",
                            mode: "rename",
                            id: doc.id,
                            title: doc.title,
                          })
                        }
                      >
                        <Pencil className="!size-3" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-7 text-muted-foreground"
                        aria-label={`Delete ${doc.title}`}
                        onClick={() =>
                          openEdit({
                            kind: "document",
                            mode: "delete",
                            id: doc.id,
                            title: doc.title,
                          })
                        }
                        disabled={doc.status === "deleting"}
                      >
                        <Trash2 className="!size-3" />
                      </Button>
                      {doc.error_code && (
                        <span className="truncate text-[10px] text-destructive">
                          {doc.error_code.replaceAll("_", " ")}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
                {docCursor && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="w-full"
                    disabled={!!busy}
                    onClick={() =>
                      action("more", async () => {
                        const result = await api.documents(docCursor);
                        setDocuments((items) => [
                          ...items,
                          ...result.items.filter(
                            (doc) => !items.some((item) => item.id === doc.id),
                          ),
                        ]);
                        setDocCursor(result.next_cursor);
                      })
                    }
                  >
                    Load more documents
                  </Button>
                )}
              </>
            ) : (
              <>
                {filteredConversations.length === 0 && (
                  <p className="px-4 py-10 text-center text-xs text-muted-foreground">
                    Your conversations will appear here.
                  </p>
                )}
                {filteredConversations.map((chat) => (
                  <div
                    key={chat.id}
                    className={cn(
                      "mb-1 rounded-lg p-2 hover:bg-muted",
                      active?.id === chat.id && "bg-accent",
                    )}
                  >
                    <button
                      className="flex w-full min-w-0 items-center gap-2 text-left"
                      onClick={() => {
                        selectConversation(chat);
                      }}
                    >
                      <MessageSquare className="size-4 shrink-0 text-muted-foreground" />
                      <span className="truncate text-[13px]">{chat.title}</span>
                    </button>
                    <div className="ml-5 mt-1 flex items-center gap-1">
                      <span className="mr-auto text-[10px] text-muted-foreground">
                        {chat.scope_available
                          ? `${chat.document_ids.length} documents`
                          : "Sources unavailable"}
                      </span>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-7"
                        aria-label={`Rename ${chat.title}`}
                        onClick={() =>
                          openEdit({
                            kind: "conversation",
                            mode: "rename",
                            id: chat.id,
                            title: chat.title,
                          })
                        }
                      >
                        <Pencil className="!size-3" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-7"
                        aria-label={`Delete ${chat.title}`}
                        onClick={() =>
                          openEdit({
                            kind: "conversation",
                            mode: "delete",
                            id: chat.id,
                            title: chat.title,
                          })
                        }
                      >
                        <Trash2 className="!size-3" />
                      </Button>
                    </div>
                  </div>
                ))}
                {convCursor && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="w-full"
                    disabled={!!busy}
                    onClick={() =>
                      action("more", async () => {
                        const result = await api.conversations(convCursor);
                        setConversations((items) => [
                          ...items,
                          ...result.items.filter((chat) => !items.some((item) => item.id === chat.id)),
                        ]);
                        setConvCursor(result.next_cursor);
                      })
                    }
                  >
                    Load more chats
                  </Button>
                )}
              </>
            )}
          </div>
          <div className="shrink-0 border-t p-3">
            <Button
              variant="outline"
              className="w-full"
              onClick={createChat}
              disabled={!selectedIds.length || !!busy}
            >
              <Plus />
              New conversation
              {selectedIds.length > 0 && (
                <span className="ml-auto rounded bg-muted px-1.5 text-xs">
                  {selectedIds.length}
                </span>
              )}
            </Button>
            <p className="mt-2 px-1 text-center text-[10px] text-muted-foreground">
              Select up to 10 ready documents to chat.
            </p>
          </div>
    </>
  );
  return (
    <Sheet open={libraryOpen && !desktop} onOpenChange={setLibraryOpen}>
    <div className="flex h-dvh min-h-0 flex-col overflow-hidden">
      {skipLinks.map(({ pane: destination, label }) => (
        <a
          key={destination}
          href={`#${destination}`}
          className="sr-only z-50 focus:not-sr-only focus:absolute focus:bg-card focus:p-3"
          onClick={(event: MouseEvent<HTMLAnchorElement>) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            if (!desktop && pane !== destination) flushSync(() => setPane(destination));
            document.getElementById(destination)?.focus();
          }}
        >
          {label}
        </a>
      ))}
      <header className="flex h-16 shrink-0 items-center justify-between border-b bg-card px-5">
        <Brand compact />
        <div className="hidden items-center gap-2 text-xs text-muted-foreground md:flex">
          <span className="size-1.5 rounded-full bg-success" />
          Private workspace
        </div>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            aria-label={`Use ${theme === "dark" ? "light" : "dark"} theme`}
          >
            {theme === "dark" ? <Sun /> : <Moon />}
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={signOut}
            disabled={!!busy}
            aria-label="Sign out"
          >
            <LogOut />
          </Button>
          <span
            className="ml-2 grid size-8 place-items-center rounded-full border bg-muted text-xs font-semibold"
            title={user.email}
          >
            {user.email?.slice(0, 2).toUpperCase() || "ME"}
          </span>
        </div>
      </header>
      <nav
        className={cn("flex shrink-0 gap-1 border-b bg-card p-2", desktop && "hidden")}
        aria-label="Workspace panels"
      >
        <SheetTrigger asChild>
          <Button variant={libraryOpen ? "secondary" : "ghost"} size="sm" className="min-h-11 flex-1">
            <Library /> Library
          </Button>
        </SheetTrigger>
        {(
          [
            ["chat", MessageSquare, "Chat"],
            ["sources", FileText, "Sources"],
          ] as const
        ).map(([name, Icon, label]) => (
          <Button
            key={name}
            variant={pane === name ? "secondary" : "ghost"}
            size="sm"
            className="min-h-11 flex-1"
            onClick={() => setPane(name)}
            aria-current={pane === name ? "page" : undefined}
          >
            <Icon />
            {label}
          </Button>
        ))}
      </nav>
      {error && (
        <div
          className="flex shrink-0 items-center gap-3 border-b border-destructive/20 bg-destructive/5 px-5 py-3 text-sm text-destructive"
          role="alert"
        >
          <span className="flex-1">{error}</span>
          {error.includes("session expired") && (
            <Button variant="outline" size="sm" onClick={reauthenticate}>Sign in again</Button>
          )}
          {uploadFailure && (
            <Button
              variant="outline"
              size="sm"
              disabled={!!busy}
              onClick={() => upload(uploadFailure.file, uploadFailure.key)}
            >
              Retry upload
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            className="size-7"
            onClick={() => setError("")}
            aria-label="Dismiss error"
          >
            <X />
          </Button>
        </div>
      )}
      <div
        ref={layoutContainer}
        className="workspace-grid min-h-0 flex-1"
        data-layout={desktop ? "desktop" : "tabs"}
        style={desktop ? { gridTemplateColumns: `${widths.library}px 8px minmax(360px, 1fr) 8px ${widths.sources}px` } : undefined}
      >
        {desktop ? (
          <aside id="document-library" aria-label="Document library" className="workspace-pane flex min-h-0 flex-col border-r bg-card">
            {libraryContent}
          </aside>
        ) : (
          <SheetContent onCloseAutoFocus={(event) => {
            if (layoutContainer.current?.dataset.layout === "desktop") {
              event.preventDefault();
              libraryFocusRef.current?.focus({ preventScroll: true });
            }
          }}>
            <SheetTitle className="absolute left-4 top-5 text-sm font-semibold">Document library</SheetTitle>
            <SheetDescription className="sr-only">Upload documents, choose a conversation, and manage your private library.</SheetDescription>
            {libraryContent}
          </SheetContent>
        )}
        {desktop && <PaneSeparator pane="library" value={widths.library} minimum={200} maximum={widths.libraryMax}
          onResize={(value) => widths.resize("library", value)} />}
        <section
          id="chat"
          aria-label="AI conversation"
          tabIndex={-1}
          className={cn(
            "workspace-pane min-h-0 min-w-0 flex-col bg-background",
            pane === "chat" ? "flex" : "pane-hidden",
          )}
        >
          <div className="flex h-16 shrink-0 items-center gap-3 border-b px-6">
            <span className="grid size-8 place-items-center rounded-lg border bg-card">
              <MessageSquare className="size-4 text-muted-foreground" />
            </span>
            <div className="min-w-0">
              <h1 className="truncate text-sm font-semibold">
                {active?.title || "A new perspective"}
              </h1>
              <p className="text-xs text-muted-foreground">
                {active
                  ? `${active.document_ids.length} documents in this conversation`
                  : "Your documents, connected to your questions"}
              </p>
            </div>
            {active && (
              <Button
                variant="ghost"
                size="icon"
                className="ml-auto"
                aria-label="Rename conversation"
                onClick={() =>
                  openEdit({
                    kind: "conversation",
                    mode: "rename",
                    id: active.id,
                    title: active.title,
                  })
                }
              >
                <Pencil />
              </Button>
            )}
          </div>
          {active ? (
            <ChatPanel
              key={active.id}
              api={api}
              conversation={active}
              documents={documents}
              onCitation={openSource}
              onUnauthorized={reauthenticate}
            />
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center px-8 py-12 text-center">
              <div className="mb-6 grid size-16 place-items-center rounded-2xl border bg-card shadow-sm">
                <MessageSquare className="size-7 text-primary" />
              </div>
              <h2 className="text-2xl font-semibold tracking-tight">
                See what your documents know.
              </h2>
              <p className="mt-3 max-w-sm text-sm leading-6 text-muted-foreground">
                Ask a question. Explore a diagram. Follow the evidence back to
                the original page.
              </p>
              <div className="mt-9 w-full max-w-sm space-y-3 rounded-xl border bg-card p-5 text-left">
                <div className="flex items-center gap-3">
                  <span className="grid size-6 place-items-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
                    1
                  </span>
                  <p className="text-xs">Upload a PDF or scanned document</p>
                </div>
                <div className="flex items-center gap-3">
                  <span className="grid size-6 place-items-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
                    2
                  </span>
                  <p className="text-xs">
                    Select ready documents in your library
                  </p>
                </div>
                <div className="flex items-center gap-3">
                  <span className="grid size-6 place-items-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
                    3
                  </span>
                  <p className="text-xs">Start a conversation and ask away</p>
                </div>
              </div>
              <Button
                variant="ghost"
                size="sm"
                className={cn("mt-5", desktop && "hidden")}
                onClick={() => {
                  if (desktop) libraryFocusRef.current?.focus();
                  else setLibraryOpen(true);
                }}
              >
                Open your library
                <ArrowUpRight />
              </Button>
            </div>
          )}
        </section>
        {desktop && <PaneSeparator pane="sources" value={widths.sources} minimum={400} maximum={widths.sourcesMax}
          onResize={(value) => widths.resize("sources", value)} />}
        <section
          id="sources"
          aria-label="Source viewer"
          tabIndex={-1}
          className={cn(
            "workspace-pane min-h-0 min-w-0 flex-col border-l bg-muted/70",
            pane === "sources" ? "flex" : "pane-hidden",
          )}
        >
          <PdfViewer
            api={api}
            target={target}
            document={selectedDocument}
            onPage={(page) =>
              setTarget((old) =>
                old
                  ? { ...old, page, pageId: undefined, citationId: undefined }
                  : null,
              )
            }
            onBack={() => {
              setPane("chat");
              requestAnimationFrame(() => document.getElementById("question")?.focus());
            }}
          />
        </section>
      </div>
      <Dialog
        open={!!edit}
        onOpenChange={(open) => {
          if (!open && !busy) setEdit(null);
        }}
      >
        <DialogContent>
          <DialogTitle className="text-lg font-semibold">
            {edit?.mode === "delete" ? "Delete" : "Rename"} {edit?.kind}
          </DialogTitle>
          <DialogDescription className="mb-5 mt-2 text-sm text-muted-foreground">
            {edit?.mode === "delete"
              ? `Delete “${edit.title}”? ${edit.kind === "document" ? "Its private sources will be removed and conversations using it can no longer accept questions." : "This conversation and its messages will be removed."}`
              : "Choose a clear name to find this again."}
          </DialogDescription>
          <form onSubmit={saveEdit}>
            {edit?.mode === "rename" && (
              <>
                <label htmlFor="item-title" className="sr-only">
                  Name
                </label>
                <Input
                  id="item-title"
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  required
                  maxLength={200}
                  autoFocus
                />
              </>
            )}
            <div className="mt-6 flex justify-end gap-2">
              <Button
                variant="outline"
                onClick={() => setEdit(null)}
                disabled={!!busy}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant={edit?.mode === "delete" ? "destructive" : "default"}
                disabled={!!busy || (edit?.mode === "rename" && !title.trim())}
              >
                {busy === "edit" && <Loader2 className="animate-spin" />}
                {edit?.mode === "delete" ? "Delete" : "Save name"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
    </Sheet>
  );
}
