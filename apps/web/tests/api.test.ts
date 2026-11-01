import { describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError, validatePdf } from "@/lib/api/client";
import { readConfig } from "@/lib/config";
describe("authorized transport", () => {
  it("sends bearer only to configured API and prevents credential redirects", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ items: [], next_cursor: null })),
      );
    vi.stubGlobal("fetch", fetcher);
    await new ApiClient(
      "https://api.example.com",
      async () => "test-token",
    ).documents();
    const [url, options] = fetcher.mock.calls[0];
    expect(url).toBe("https://api.example.com/v1/documents?limit=100");
    expect(options.headers.get("Authorization")).toBe("Bearer test-token");
    expect(options).toMatchObject({
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
    });
  });
  it("does not request private data without an authenticated session", async () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    const api = new ApiClient("https://api.example.com", async () => {
      throw new ApiError(401, "unauthenticated", "Session expired");
    });
    await expect(api.documents()).rejects.toMatchObject({ status: 401 });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("keeps multipart boundary browser-controlled and reuses upload key", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ document: {}, job: {} }), {
        status: 202,
      }),
    );
    vi.stubGlobal("fetch", fetcher);
    await new ApiClient("https://api.example.com", async () => "token").upload(
      new File(["%PDF-test"], "notes.pdf", { type: "application/pdf" }),
      "same-key",
    );
    expect(fetcher.mock.calls[0][1].headers.get("Content-Type")).toBeNull();
    expect(fetcher.mock.calls[0][1].headers.get("Idempotency-Key")).toBe(
      "same-key",
    );
    expect(fetcher.mock.calls[0][1].body.get("file").name).toBe("notes.pdf");
  });
  it("uses safe authorization errors and suppresses unexpected server payloads", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: { code: "unauthenticated", message: "SERVER_SECRET" },
          }),
          { status: 401 },
        ),
      ),
    );
    await expect(
      new ApiClient("https://api.example.com", async () => "token").documents(),
    ).rejects.toThrow("Your session expired. Sign in again.");
  });
  it("refuses further network operations after account workspace cancellation", async () => {
    const fetcher = vi.fn((_url, init) => {
      if (init.signal.aborted)
        return Promise.reject(new DOMException("Aborted", "AbortError"));
      return Promise.resolve(new Response("{}"));
    });
    vi.stubGlobal("fetch", fetcher);
    const api = new ApiClient("https://api.example.com", async () => "token");
    api.cancel();
    await expect(api.documents()).rejects.toMatchObject({ name: "AbortError" });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("keeps the original cancellation generation while authentication resolves", async () => {
    let resolveToken!: (token: string) => void;
    const token = new Promise<string>((resolve) => { resolveToken = resolve; });
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    const api = new ApiClient("https://api.example.com", () => token);
    const pending = api.documents();
    const rejected = expect(pending).rejects.toMatchObject({ name: "AbortError" });
    api.cancel();
    api.activate();
    resolveToken("fixture-token");
    await rejected;
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("does not relabel an aborted fetch as a network failure after client reactivation", async () => {
    const fetcher = vi.fn((_url, init) => new Promise((_resolve, reject) => {
      init.signal.addEventListener("abort", () => reject(new DOMException("Cancelled", "AbortError")), { once: true });
    }));
    vi.stubGlobal("fetch", fetcher);
    const api = new ApiClient("https://api.example.com", async () => "fixture-token");
    const pending = api.documents();
    const rejected = expect(pending).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
    api.cancel();
    api.activate();
    await rejected;
  });
});
describe("configuration and input boundaries", () => {
  it("rejects placeholders and remote insecure API URLs", () => {
    expect(readConfig({}).config).toBeNull();
    const env = {
      NEXT_PUBLIC_SUPABASE_URL: "https://project.supabase.co",
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_example",
      NEXT_PUBLIC_API_BASE_URL: "http://remote.example.com",
      NEXT_PUBLIC_APP_URL: "http://localhost:3000",
    };
    expect(readConfig(env).missing).toContain("NEXT_PUBLIC_API_BASE_URL");
    expect(
      readConfig({
        ...env,
        NEXT_PUBLIC_API_BASE_URL: "https://api.example.com",
      }).config,
    ).not.toBeNull();
  });
  it("accepts browser key formats and rejects privileged or malformed keys", () => {
    const env = {
      NEXT_PUBLIC_SUPABASE_URL: "https://project.supabase.co",
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_example",
      NEXT_PUBLIC_API_BASE_URL: "https://api.example.com",
      NEXT_PUBLIC_APP_URL: "http://localhost:3000",
    };
    const legacyKey = (role: string) =>
      `eyJhbGciOiJIUzI1NiJ9.${btoa(JSON.stringify({ role }))}.signature`;
    for (const key of ["sb_publishable_example", legacyKey("anon")]) {
      expect(
        readConfig({ ...env, NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: key }).config,
      ).not.toBeNull();
    }
    for (const key of [
      "sb_secret_server_only",
      legacyKey("service_role"),
      legacyKey("authenticated"),
      "invalid-key",
    ]) {
      const result = readConfig({
        ...env,
        NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: key,
      });
      expect(result.config).toBeNull();
      expect(result.missing).toContain("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY");
      expect(JSON.stringify(result)).not.toContain(key);
    }
  });
  it("rejects oversized, empty, and non-PDF uploads before network use", () => {
    expect(
      validatePdf({
        name: "notes.pdf",
        type: "application/pdf",
        size: 52_428_801,
      }),
    ).toContain("50 MiB");
    expect(
      validatePdf({ name: "notes.pdf", type: "application/pdf", size: 0 }),
    ).toContain("empty");
    expect(
      validatePdf({ name: "notes.png", type: "image/png", size: 20 }),
    ).toContain("PDF");
    expect(validatePdf({ name: "notes.PDF", type: "", size: 30 })).toBeNull();
  });
});
