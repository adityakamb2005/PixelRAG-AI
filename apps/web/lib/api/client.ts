import type { components, operations } from "./generated";
export type DocumentRecord = components["schemas"]["Document"];
export type Conversation = components["schemas"]["Conversation"];
export type Message = components["schemas"]["Message"];
export type Citation = components["schemas"]["Citation"];
export type Page = components["schemas"]["Page"];
export type Job = components["schemas"]["Job"];
export type SignedAsset =
  components["responses"]["SignedAsset"]["content"]["application/json"];
type Accepted =
  components["responses"]["DocumentAccepted"]["content"]["application/json"];
type List<T> = { items: T[]; next_cursor: string | null };
type Turn =
  operations["askQuestion"]["responses"][201]["content"]["application/json"];
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}
const safeMessages: Record<number, string> = {
  400: "Check your request and try again.",
  401: "Your session expired. Sign in again.",
  404: "This item is unavailable or has been deleted.",
  409: "This operation is already running or a document is not ready.",
  413: "Choose a PDF smaller than 50 MiB.",
  415: "Only PDF files are supported.",
  422: "Check the form values and try again.",
  429: "Too many requests. Wait a moment and try again.",
  502: "The AI service is temporarily unavailable.",
  503: "The service is temporarily unavailable.",
  504: "The answer took too long. Check the conversation before retrying.",
};
export function errorMessage(error: unknown) {
  return error instanceof ApiError
    ? error.message
    : "Something went wrong. Please try again.";
}
export function isAbort(error: unknown) {
  return error instanceof DOMException && error.name === "AbortError";
}
export class ApiClient {
  private controller = new AbortController();
  constructor(
    private baseUrl: string,
    private token: () => Promise<string>,
  ) {}
  activate() {
    if (this.controller.signal.aborted) this.controller = new AbortController();
  }
  cancel() {
    this.controller.abort();
  }
  async request<T>(
    path: string,
    init: RequestInit = {},
    deadline = 120_000,
  ): Promise<T> {
    const cancellation = this.controller.signal;
    const token = await this.token();
    if (cancellation.aborted) throw new DOMException("Cancelled", "AbortError");
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${token}`);
    if (init.body && !(init.body instanceof FormData))
      headers.set("Content-Type", "application/json");
    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        ...init,
        headers,
        cache: "no-store",
        credentials: "omit",
        redirect: "error",
        signal: AbortSignal.any([
          cancellation,
          AbortSignal.timeout(deadline),
        ]),
      });
    } catch {
      if (cancellation.aborted)
        throw new DOMException("Cancelled", "AbortError");
      throw new ApiError(
        0,
        "network_error",
        "Connection interrupted. Your request may have reached the server; retry to recover its outcome.",
      );
    }
    if (!response.ok) {
      const payload = (await response.json().catch(() => null)) as {
        error?: { code?: string; request_id?: string };
      } | null;
      const code = payload?.error?.code;
      throw new ApiError(
        response.status,
        code && /^[a-z_]{1,80}$/.test(code) ? code : "request_failed",
        safeMessages[response.status] ??
          "The request could not be completed. Please try again.",
        payload?.error?.request_id,
      );
    }
    return response.status === 204
      ? (undefined as T)
      : ((await response.json()) as T);
  }
  documents(cursor?: string) {
    return this.request<List<DocumentRecord>>(
      `/v1/documents?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
    );
  }
  document(id: string) {
    return this.request<DocumentRecord>(`/v1/documents/${id}`);
  }
  upload(file: File, key: string) {
    const body = new FormData();
    body.set("file", file);
    return this.request<Accepted>(
      "/v1/documents",
      { method: "POST", headers: { "Idempotency-Key": key }, body },
      180_000,
    );
  }
  renameDocument(id: string, title: string) {
    return this.request<DocumentRecord>(`/v1/documents/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
  }
  deleteDocument(id: string) {
    return this.request<DocumentRecord>(`/v1/documents/${id}`, {
      method: "DELETE",
    });
  }
  retryDocument(id: string) {
    return this.request<Accepted>(`/v1/documents/${id}/retry`, {
      method: "POST",
    });
  }
  job(id: string) {
    return this.request<Job>(`/v1/documents/${id}/jobs/latest`);
  }
  pages(id: string) {
    return this.request<{ items: Page[] }>(`/v1/documents/${id}/pages`);
  }
  asset(id: string) {
    return this.request<SignedAsset>(`/v1/documents/${id}/content`);
  }
  conversations(cursor?: string) {
    return this.request<List<Conversation>>(
      `/v1/conversations?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
    );
  }
  conversation(id: string) {
    return this.request<Conversation>(`/v1/conversations/${id}`);
  }
  createConversation(ids: string[]) {
    return this.request<Conversation>("/v1/conversations", {
      method: "POST",
      body: JSON.stringify({ document_ids: ids, title: "New conversation" }),
    });
  }
  renameConversation(id: string, title: string) {
    return this.request<Conversation>(`/v1/conversations/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
  }
  deleteConversation(id: string) {
    return this.request<void>(`/v1/conversations/${id}`, { method: "DELETE" });
  }
  messages(id: string, cursor?: string) {
    return this.request<List<Message>>(
      `/v1/conversations/${id}/messages?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
    );
  }
  ask(id: string, content: string, key: string) {
    return this.request<Turn>(`/v1/conversations/${id}/messages`, {
      method: "POST",
      headers: { "Idempotency-Key": key },
      body: JSON.stringify({ content, top_k: 5 }),
    });
  }
}
export function validatePdf(
  file: Pick<File, "name" | "size" | "type">,
): string | null {
  if (file.size === 0) return "This PDF is empty.";
  if (file.size > 52_428_800) return "Choose a PDF smaller than 50 MiB.";
  if (
    !/\.pdf$/i.test(file.name) ||
    (file.type && file.type !== "application/pdf")
  )
    return "Choose a PDF file, including a scanned PDF.";
  return null;
}
