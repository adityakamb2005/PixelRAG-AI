import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { PdfViewer } from "@/components/pdf-viewer";
import type { ApiClient } from "@/lib/api/client";
const mocks = vi.hoisted(() => ({
  getPage: vi.fn(),
  getDocument: vi.fn(),
  destroy: vi.fn(),
  render: vi.fn(),
}));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: { workerSrc: "" },
  getDocument: mocks.getDocument,
}));
beforeEach(() => {
  vi.clearAllMocks();
  mocks.render.mockReturnValue({ promise: Promise.resolve(), cancel: vi.fn() });
  mocks.getPage.mockResolvedValue({
    getViewport: () => ({ width: 600, height: 800 }),
    render: mocks.render,
  });
  mocks.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 5, getPage: mocks.getPage }),
    destroy: mocks.destroy,
  });
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockImplementation(
        async () => new Response(new Uint8Array([37, 80, 68, 70])),
      ),
  );
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private callback: ResizeObserverCallback) {}
      observe() {
        this.callback(
          [{ contentRect: { width: 600 } } as ResizeObserverEntry],
          this as unknown as ResizeObserver,
        );
      }
      disconnect() {}
    },
  );
});
function fixture(pageMatch = true) {
  const methods = {
    pages: vi.fn().mockResolvedValue({
      items: [{ id: pageMatch ? "page3" : "other-page", page_number: 3 }],
    }),
    asset: vi.fn().mockResolvedValue({
      url: "https://storage.example.com/signed.pdf",
      expires_at: new Date(Date.now() + 300_000).toISOString(),
      content_type: "application/pdf",
    }),
  };
  return { methods, api: methods as unknown as ApiClient };
}
it("authorizes citation page membership before loading and rendering exact original page", async () => {
  const { methods, api } = fixture();
  const onPage = vi.fn();
  render(
    <PdfViewer
      api={api}
      target={{
        documentId: "doc",
        page: 3,
        pageId: "page3",
        citationId: "citation",
      }}
      onPage={onPage}
      onBack={vi.fn()}
    />,
  );
  await waitFor(() => expect(mocks.getPage).toHaveBeenCalledWith(3));
  expect(methods.pages).toHaveBeenCalledWith("doc");
  expect(methods.asset).toHaveBeenCalledWith("doc");
  expect(
    screen.getByRole("img", { name: "Original PDF page 3" }),
  ).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(onPage).toHaveBeenCalledWith(4);
  await userEvent.click(screen.getByRole("button", { name: "Refresh source" }));
  await waitFor(() => expect(methods.asset).toHaveBeenCalledTimes(2));
  await waitFor(() =>
    expect(
      mocks.getPage.mock.calls.filter((args) => args[0] === 3).length,
    ).toBeGreaterThanOrEqual(2),
  );
});
it("does not sign or display a mismatched/deleted citation page", async () => {
  const { methods, api } = fixture(false);
  render(
    <PdfViewer
      api={api}
      target={{
        documentId: "doc",
        page: 3,
        pageId: "page3",
        citationId: "citation",
      }}
      onPage={vi.fn()}
      onBack={vi.fn()}
    />,
  );
  await screen.findByRole("alert");
  expect(methods.asset).not.toHaveBeenCalled();
});
it("rejects a cited page absent from the original PDF instead of clamping to a different page", async () => {
  const { methods, api } = fixture();
  methods.pages.mockResolvedValue({ items: [{ id: "page7", page_number: 7 }] });
  render(
    <PdfViewer
      api={api}
      target={{ documentId: "doc", page: 7, pageId: "page7", citationId: "citation" }}
      onPage={vi.fn()}
      onBack={vi.fn()}
    />,
  );
  await screen.findByRole("alert");
  expect(mocks.getPage).not.toHaveBeenCalled();
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
});

it.each([0, -1, 1.5])("rejects invalid original page %s without replacing it with page one", async (page) => {
  const { api } = fixture();
  render(<PdfViewer api={api} target={{ documentId: "doc", page }} onPage={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole("alert");
  expect(mocks.getPage).not.toHaveBeenCalled();
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
});

it("re-authorizes an expired source once and keeps the original selected page", async () => {
  const { methods, api } = fixture();
  vi.mocked(fetch).mockResolvedValueOnce(new Response("expired", { status: 403 }));
  render(<PdfViewer api={api} target={{ documentId: "doc", page: 3, pageId: "page3" }} onPage={vi.fn()} onBack={vi.fn()} />);
  await waitFor(() => expect(mocks.getPage).toHaveBeenCalledWith(3));
  expect(methods.asset).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenLastCalledWith(expect.any(String), expect.objectContaining({
    redirect: "error", credentials: "omit", referrerPolicy: "no-referrer",
  }));
});

it("stops after a repeated signed-source denial", async () => {
  const { methods, api } = fixture();
  vi.mocked(fetch).mockImplementation(async () => new Response("denied", { status: 403 }));
  render(<PdfViewer api={api} target={{ documentId: "doc", page: 3 }} onPage={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole("alert");
  expect(methods.asset).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(mocks.getDocument).not.toHaveBeenCalled();
});

it("rejects an oversized declared PDF before reading it into PDF.js", async () => {
  const { api } = fixture();
  vi.mocked(fetch).mockResolvedValue(new Response(new Uint8Array([37, 80, 68, 70]), {
    headers: { "Content-Length": "52428801" },
  }));
  render(<PdfViewer api={api} target={{ documentId: "doc", page: 1 }} onPage={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole("alert");
  expect(mocks.getDocument).not.toHaveBeenCalled();
});

it("cancels an oversized chunked response at the byte limit", async () => {
  const { api } = fixture();
  const cancel = vi.fn();
  let chunk = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      controller.enqueue(new Uint8Array(chunk++ === 0 ? 52_428_800 : 1));
    },
    cancel,
  });
  vi.mocked(fetch).mockResolvedValue(new Response(body));
  render(<PdfViewer api={api} target={{ documentId: "doc", page: 1 }} onPage={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole("alert");
  expect(cancel).toHaveBeenCalledTimes(1);
  expect(mocks.getDocument).not.toHaveBeenCalled();
});

it.each(["http://storage.example.com/private.pdf", "https://user:password@storage.example.com/private.pdf"])(
  "rejects an unsafe signed source URL before fetching", async (url) => {
    const { methods, api } = fixture();
    methods.asset.mockResolvedValue({ url, expires_at: new Date(Date.now() + 300_000).toISOString(), content_type: "application/pdf" });
    render(<PdfViewer api={api} target={{ documentId: "doc", page: 1 }} onPage={vi.fn()} onBack={vi.fn()} />);
    await screen.findByRole("alert");
    expect(fetch).not.toHaveBeenCalled();
    expect(mocks.getDocument).not.toHaveBeenCalled();
  },
);

it("cancels an in-flight canvas render and destroys the PDF when its source is cleared", async () => {
  const { api } = fixture();
  const cancel = vi.fn();
  mocks.render.mockReturnValue({ promise: new Promise(() => {}), cancel });
  const props = { api, onPage: vi.fn(), onBack: vi.fn() };
  const view = render(<PdfViewer {...props} target={{ documentId: "doc", page: 1 }} />);
  await waitFor(() => expect(mocks.render).toHaveBeenCalled());
  view.rerender(<PdfViewer {...props} target={null} />);
  await waitFor(() => expect(cancel).toHaveBeenCalled());
  expect(mocks.destroy).toHaveBeenCalled();
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
});
