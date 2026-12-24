"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Markdown from "react-markdown";
import {
  ArrowUp,
  ArrowDown,
  ArrowUpRight,
  FileText,
  Loader2,
  RefreshCw,
  ScanLine,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  ApiClient,
  ApiError,
  errorMessage,
  isAbort,
  type Citation,
  type Conversation,
  type DocumentRecord,
  type Message,
} from "@/lib/api/client";
export function ChatPanel({
  api,
  conversation,
  documents,
  onCitation,
  onUnauthorized,
}: {
  api: ApiClient;
  conversation: Conversation;
  documents: DocumentRecord[];
  onCitation: (citation: Citation) => void;
  onUnauthorized: () => void;
}) {
  const [history, setHistory] = useState<Message[]>([]);
  const [unpagedMessages, setUnpagedMessages] = useState<Message[]>([]);
  const messages = useMemo(() => {
    // The API paginates oldest first. A newly sent turn may be beyond the
    // current cursor, so keep it after loaded history until a page includes it.
    const loaded = new Set(history.map((item) => item.id));
    return [...history, ...unpagedMessages.filter((item) => !loaded.has(item.id))];
  }, [history, unpagedMessages]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [historyReady, setHistoryReady] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [submitted, setSubmitted] = useState("");
  const [attempt, setAttempt] = useState<{
    content: string;
    key: string;
    uncertain: boolean;
  } | null>(null);
  const [scopeBlocked, setScopeBlocked] = useState(false);
  const [newMessages, setNewMessages] = useState(false);
  const scopeAvailable = conversation.scope_available && !scopeBlocked;
  const scroll = useRef<HTMLDivElement>(null);
  const alive = useRef(true);
  const requestLock = useRef(false);
  const shouldFollow = useRef(true);
  const loadedPages = useRef(1);
  const historyVersion = useRef(0);
  const observedMessages = useRef(new Map<string, Message["status"]>());
  const observeMessages = useCallback((items: Message[], historyOnly = false) => {
    const arrived = items.some((item) => item.role === "assistant" && item.status !== "pending" &&
      observedMessages.current.get(item.id) !== item.status);
    if (arrived && !historyOnly && !shouldFollow.current) setNewMessages(true);
    for (const item of items) observedMessages.current.set(item.id, item.status);
  }, []);
  const reconcileUnpaged = useCallback((items: Message[]) => {
    const loaded = new Set(items.map((item) => item.id));
    setUnpagedMessages((previous) => {
      const remaining = previous.filter((item) => !loaded.has(item.id));
      return remaining.length === previous.length ? previous : remaining;
    });
  }, []);
  const refresh = useCallback(async (shouldApply: () => boolean = () => true) => {
    const version = ++historyVersion.current;
    const items: Message[] = [];
    let next: string | null = null;
    const pageCount = loadedPages.current;
    for (let page = 0; page < pageCount; page++) {
      const result = await api.messages(conversation.id, next ?? undefined);
      items.push(...result.items);
      next = result.next_cursor;
      if (!next) break;
    }
    if (alive.current && version === historyVersion.current && shouldApply()) {
      observeMessages(items);
      setHistory(items);
      reconcileUnpaged(items);
      setCursor(next);
      setHistoryReady(true);
    }
  }, [api, conversation.id, observeMessages, reconcileUnpaged]);
  useEffect(() => {
    alive.current = true;
    refresh()
      .catch((err) => {
        if (alive.current && !isAbort(err)) setError(errorMessage(err));
      })
      .finally(() => {
        if (alive.current) setLoading(false);
      });
    return () => {
      alive.current = false;
    };
  }, [refresh]);
  useEffect(() => {
    if (shouldFollow.current && scroll.current)
      scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [messages, pending]);
  const hasPending = messages.some((message) => message.status === "pending");
  useEffect(() => {
    if (!hasPending || pending || loading) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        await refresh(() => !stopped);
      } catch (err) {
          if (!stopped && !isAbort(err)) setError(errorMessage(err));
      } finally {
        if (!stopped) timer = setTimeout(poll, 3500);
      }
    }
    timer = setTimeout(poll, 3500);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [hasPending, pending, loading, refresh]);
  async function send(content: string, key = crypto.randomUUID()) {
    if (requestLock.current || !scopeAvailable || hasPending || loading || !historyReady || !content.trim()) return;
    requestLock.current = true;
    historyVersion.current++;
    setPending(true);
    setError("");
    setSubmitted(content);
    try {
      const result = await api.ask(conversation.id, content, key);
      if (!alive.current) return;
      observeMessages([result.user_message, result.assistant_message]);
      const turn = [result.user_message, result.assistant_message];
      const ids = new Set(turn.map((item) => item.id));
      setUnpagedMessages((items) => [...items.filter((item) => !ids.has(item.id)), ...turn]);
      if (result.assistant_message.status === "failed") {
        setAttempt({ content, key, uncertain: false });
        setError(
          "This answer could not be completed. You can start a new attempt.",
        );
      } else {
        setAttempt(null);
        setDraft("");
      }
    } catch (err) {
      if (!alive.current || isAbort(err)) return;
      const unavailable =
        err instanceof ApiError &&
        (err.status === 404 ||
          (err.status === 409 &&
            ["not_ready", "scope_unavailable"].includes(err.code)));
      const uncertain =
        !(err instanceof ApiError) || [0, 409].includes(err.status);
      if (unavailable) {
        setScopeBlocked(true);
        setAttempt(null);
      } else setAttempt({ content, key, uncertain });
      setError(errorMessage(err));
      try {
        await refresh();
      } catch {
        /* Keep the original actionable error. */
      }
    } finally {
      requestLock.current = false;
      if (alive.current) {
        setPending(false);
        setSubmitted("");
      }
    }
  }
  async function loadMore() {
    if (!cursor) return;
    const version = ++historyVersion.current;
    setLoading(true);
    try {
      const result = await api.messages(conversation.id, cursor);
      if (alive.current && version === historyVersion.current) {
        loadedPages.current++;
        observeMessages(result.items, true);
        setHistory((items) => {
          const loaded = new Set(items.map((item) => item.id));
          return [...items, ...result.items.filter((item) => !loaded.has(item.id))];
        });
        reconcileUnpaged(result.items);
        setCursor(result.next_cursor);
      }
    } catch (err) {
      if (!isAbort(err) && alive.current) setError(errorMessage(err));
    } finally {
      if (alive.current) setLoading(false);
    }
  }
  async function reloadHistory() {
    setLoading(true);
    setError("");
    try {
      await refresh();
    } catch (err) {
      if (alive.current && !isAbort(err)) setError(errorMessage(err));
    } finally {
      if (alive.current) setLoading(false);
    }
  }
  return (
    <>
      <div
        ref={scroll}
        tabIndex={-1}
        onScroll={() => {
          if (scroll.current) {
            shouldFollow.current =
              scroll.current.scrollHeight -
                scroll.current.scrollTop -
                scroll.current.clientHeight <
              100;
            if (shouldFollow.current) setNewMessages(false);
          }
        }}
        className="min-h-0 flex-1 overflow-auto px-5 py-7 md:px-8"
        aria-label="Message history"
      >
        {loading && !messages.length ? (
          <p
            role="status"
            className="flex items-center gap-2 text-sm text-muted-foreground"
          >
            <Loader2 className="size-4 animate-spin" />
            Loading conversation…
          </p>
        ) : (
          !messages.length && (
            <div className="mx-auto flex h-full max-w-sm flex-col justify-center pb-8">
              <span className="mb-5 grid size-12 place-items-center rounded-xl border bg-card">
                <ScanLine className="size-6 text-primary" />
              </span>
              <h2 className="text-xl font-semibold tracking-tight">
                Start with a question.
              </h2>
              <p className="mt-3 text-sm leading-6 text-muted-foreground">
                Explore the details, connect ideas, or ask about a diagram.
                Answers link back to the original pages.
              </p>
              <div className="mt-5 flex flex-wrap gap-2">
                {conversation.document_ids.map((id) => (
                  <span
                    key={id}
                    className="inline-flex max-w-full items-center gap-1.5 rounded-md border bg-card px-2 py-1 text-xs text-muted-foreground"
                  >
                    <FileText className="size-3 shrink-0" />
                    <span className="truncate">
                      {documents.find((doc) => doc.id === id)?.title ||
                        "Scoped document"}
                    </span>
                  </span>
                ))}
              </div>
            </div>
          )
        )}
        <div className="mx-auto max-w-[720px] space-y-7">
          {messages.map((message) => (
            <article
              key={message.id}
              className={
                message.role === "user"
                  ? "ml-7 rounded-xl border bg-card px-4 py-3"
                  : "pr-2"
              }
              aria-label={
                message.role === "user" ? "Your message" : "PixelRAG answer"
              }
            >
              {message.role === "assistant" && (
                <div className="mb-3 flex items-center gap-2 text-xs font-semibold">
                  <ScanLine className="size-4 text-primary" />
                  PixelRAG
                  <span className="font-normal text-muted-foreground">
                    · Visual answer
                  </span>
                </div>
              )}
              {message.status === "pending" ? (
                <p
                  role="status"
                  className="flex items-center gap-2 text-sm text-muted-foreground"
                >
                  <Loader2 className="size-3.5 animate-spin" />
                  Preparing your answer…
                </p>
              ) : message.status === "failed" ? (
                <p className="rounded-lg border border-destructive/20 bg-destructive/5 p-3 text-sm text-destructive">
                  This answer could not be completed.{" "}
                  {message.error_code && (
                    <span className="text-xs">
                      ({message.error_code.replaceAll("_", " ")})
                    </span>
                  )}
                </p>
              ) : (
                <div className="prose-answer">
                  <Markdown
                    skipHtml
                    components={{
                      a: ({ href, children }) => (
                        <a
                          href={href}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          {children}
                        </a>
                      ),
                      img: ({ alt }) => (
                        <span className="text-muted-foreground">
                          {alt ? `[Image: ${alt}]` : "[Image omitted]"}
                        </span>
                      ),
                    }}
                  >
                    {message.content || ""}
                  </Markdown>
                </div>
              )}
              {message.answer_status === "insufficient_evidence" && (
                <p className="mt-3 rounded-lg bg-muted p-3 text-xs text-muted-foreground">
                  There isn&apos;t enough supporting evidence in these documents. Try
                  a more specific question or start a conversation with other
                  documents.
                </p>
              )}
              {message.citations.length > 0 && (
                <div
                  className="mt-4 flex flex-wrap gap-2"
                  aria-label="Answer sources"
                >
                  {message.citations.map((citation) => {
                    const doc = documents.find(
                      (item) => item.id === citation.document_id,
                    );
                    const unavailable = doc?.status === "deleting";
                    return (
                      <button
                        key={citation.id}
                        disabled={unavailable}
                        onClick={() => onCitation(citation)}
                        className="flex max-w-full items-center gap-2 rounded-lg border bg-card px-2.5 py-2 text-left text-xs hover:border-primary/50 hover:bg-accent disabled:opacity-50"
                        aria-label={`Open ${doc?.title || "source document"}, page ${citation.page_number}`}
                      >
                        <span className="grid size-5 shrink-0 place-items-center rounded bg-accent text-[10px] font-semibold text-accent-foreground">
                          {citation.rank}
                        </span>
                        <span className="truncate">
                          {doc?.title || "Source document"}
                        </span>
                        <span className="shrink-0 text-muted-foreground">
                          p. {citation.page_number}
                        </span>
                        <ArrowUpRight className="size-3 shrink-0 text-muted-foreground" />
                      </button>
                    );
                  })}
                </div>
              )}
            </article>
          ))}
          {pending && (
            <div
              className="rounded-xl border border-dashed bg-card/50 p-4"
              role="status"
            >
              <p className="mb-2 line-clamp-3 text-sm">{submitted}</p>
              <p className="flex items-center gap-2 text-xs text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" />
                Preparing your answer…
              </p>
            </div>
          )}
          {cursor && (
            <Button
              variant="ghost"
              size="sm"
              onClick={loadMore}
              disabled={loading}
            >
              Load more messages
            </Button>
          )}
        </div>
      </div>
      {newMessages && (
        <div className="flex shrink-0 justify-center px-5 pb-2" role="status">
          <Button
            variant="outline"
            size="sm"
            aria-label="Show new messages"
            onClick={() => {
              shouldFollow.current = true;
              setNewMessages(false);
              if (scroll.current) {
                scroll.current.scrollTop = scroll.current.scrollHeight;
                scroll.current.focus({ preventScroll: true });
              }
            }}
          >
            <ArrowDown /> New messages
          </Button>
        </div>
      )}
      <div className="shrink-0 px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-2 md:px-8">
        {!scopeAvailable && (
          <p
            role="status"
            className="mb-3 rounded-lg border bg-card p-3 text-xs text-muted-foreground"
          >
            A source in this conversation is unavailable. Create a new
            conversation with ready documents to continue.
          </p>
        )}
        {error && (
          <div
            role="alert"
            className="mb-3 rounded-lg border border-destructive/20 bg-destructive/5 p-3"
          >
            <p className="text-xs text-destructive">{error}</p>
            {error.includes("session expired") ? (
              <Button
                variant="outline"
                size="sm"
                className="mt-2"
                onClick={onUnauthorized}
              >
                Sign in again
              </Button>
            ) : attempt ? (
                <Button
                  variant="outline"
                  size="sm"
                  className="mt-2"
                  disabled={pending || !scopeAvailable || hasPending}
                  onClick={() =>
                    send(
                      attempt.content,
                      attempt.uncertain ? attempt.key : crypto.randomUUID(),
                    )
                  }
                >
                  <RefreshCw />
                  {attempt.uncertain
                    ? "Recover request outcome"
                    : "Try a new attempt"}
                </Button>
            ) : (
              <Button variant="outline" size="sm" className="mt-2" disabled={loading} onClick={reloadHistory}>
                <RefreshCw /> Reload conversation
              </Button>
            )}
          </div>
        )}
        <form
          className="rounded-xl border border-input bg-card p-3 shadow-sm focus-within:ring-2 focus-within:ring-ring/30"
          onSubmit={(event) => {
            event.preventDefault();
            void send(draft.trim());
          }}
        >
          <label htmlFor="question" className="sr-only">
            Ask about your documents
          </label>
          <textarea
            id="question"
            rows={2}
            maxLength={8000}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            disabled={
              !historyReady || loading || pending || hasPending || !scopeAvailable || !!attempt?.uncertain
            }
            placeholder="Ask about your documents…"
            className="max-h-40 min-h-16 w-full resize-y bg-transparent text-sm outline-none placeholder:text-muted-foreground disabled:opacity-50"
            onKeyDown={(event) => {
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault();
                if (draft.trim()) void send(draft.trim());
              }
            }}
          />
          <div className="flex items-center justify-between">
            <span className="text-[10px] text-muted-foreground">
              {conversation.document_ids.length} documents · Shift + Enter for a
              new line
            </span>
            <Button
              type="submit"
              size="icon"
              className="size-8 rounded-lg max-md:size-11 pointer-coarse:size-11"
              aria-label="Send question"
              disabled={
                !draft.trim() ||
                !historyReady ||
                loading ||
                pending ||
                hasPending ||
                !scopeAvailable ||
                !!attempt?.uncertain
              }
            >
              {pending ? <Loader2 className="animate-spin" /> : <ArrowUp />}
            </Button>
          </div>
        </form>
        <p className="mt-2.5 text-center text-[10px] text-muted-foreground">
          Answers can make mistakes. Follow the sources to verify.
        </p>
        <p className="sr-only" aria-live="polite">
          {messages.at(-1)?.role === "assistant" &&
          messages.at(-1)?.status === "completed"
            ? "Answer ready. Source citations are available below the answer."
            : ""}
        </p>
      </div>
    </>
  );
}
