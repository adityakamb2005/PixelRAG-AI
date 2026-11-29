import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { PdfViewer } from "@/components/pdf-viewer";
import type { ApiClient } from "@/lib/api/client";
const mocks = vi.hoisted(() => ({
  getPage: vi.fn(),
  getDocument: vi.fn(),
  destroy: vi.fn(),
  render: vi.fn(),
  textRender: vi.fn(),
  textCancel: vi.fn(),
  annotationRender: vi.fn(),
  annotationDestroy: vi.fn(),
  annotations: vi.fn(),
}));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: { workerSrc: "" },
  getDocument: mocks.getDocument,
  TextLayer: class {
    constructor(private options: { container: HTMLElement }) {}
    render() { return mocks.textRender(this.options); }
    cancel() { mocks.textCancel(); }
  },
  AnnotationLayer: class {
    render(options: Record<string, unknown>) { return mocks.annotationRender(options); }
    destroy() { mocks.annotationDestroy(); }
  },
}));
vi.mock("pdfjs-dist/web/pdf_viewer.mjs", () => ({
  EventBus: class {},
  PDFLinkService: class { setDocument() {} setViewer() {} },
}));
beforeEach(() => {
  vi.clearAllMocks();
  mocks.render.mockReturnValue({ promise: Promise.resolve(), cancel: vi.fn() });
  mocks.getPage.mockResolvedValue({
    getViewport: () => ({ width: 600, height: 800, scale: 1, clone() { return this; } }),
    userUnit: 1,
    streamTextContent: vi.fn().mockReturnValue({}),
    getAnnotations: mocks.annotations,
    render: mocks.render,
  });
  mocks.annotations.mockResolvedValue([]);
  mocks.textRender.mockImplementation(({ container }: { container: HTMLElement }) => {
    container.textContent = "Embedded text fixture";
    return Promise.resolve();
  });
  mocks.annotationRender.mockResolvedValue(undefined);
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
  expect(await screen.findByRole("img", { name: "Original PDF page 3" })).toBeVisible();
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

it("renders original text and safe PDF links for the authorized page with active content disabled", async () => {
  const { api } = fixture();
  const onPage = vi.fn();
  mocks.annotations.mockResolvedValue([
    { id: "internal", annotationType: 2, rect: [0, 0, 100, 20], dest: [1, { name: "Fit" }] },
    { id: "unsafe", annotationType: 2, rect: [0, 20, 100, 40], url: "javascript:alert(1)" },
    { id: "form", annotationType: 20, rect: [0, 40, 100, 60] },
  ]);
  mocks.annotationRender.mockImplementation((options: {
    div: HTMLElement; annotations: Record<string, unknown>[];
    linkService: { goToDestination: (value: unknown[]) => Promise<void> };
  }) => {
    for (const item of options.annotations) {
      const link = document.createElement("a");
      link.href = "#fixture";
      link.onclick = (event) => { event.preventDefault(); void options.linkService.goToDestination(item.dest as unknown[]); };
      options.div.append(link);
    }
    return Promise.resolve();
  });
  render(<PdfViewer api={api} target={{ documentId: "doc", page: 3, pageId: "page3" }} onPage={onPage} onBack={vi.fn()} />);
  expect(await screen.findByRole("document", { name: "Selectable original PDF text, page 3" })).toHaveTextContent("Embedded text fixture");
  const link = await screen.findByRole("link", { name: "Go to linked PDF page" });
  expect(mocks.getDocument).toHaveBeenCalledWith(expect.objectContaining({ enableXfa: false, disableAutoFetch: true }));
  expect(mocks.annotationRender).toHaveBeenCalledWith(expect.objectContaining({
    renderForms: false, enableScripting: false, hasJSActions: false,
    annotations: [expect.objectContaining({ id: "internal" })],
  }));
  await userEvent.click(link);
  await waitFor(() => expect(onPage).toHaveBeenCalledWith(2));
});

it("cancels text and destroys annotation layers when the authorized source is cleared", async () => {
  const { api } = fixture();
  const props = { api, onPage: vi.fn(), onBack: vi.fn() };
  const view = render(<PdfViewer {...props} target={{ documentId: "doc", page: 1 }} />);
  await waitFor(() => expect(mocks.annotationRender).toHaveBeenCalled());
  view.rerender(<PdfViewer {...props} target={null} />);
  expect(mocks.textCancel).toHaveBeenCalled();
  expect(mocks.annotationDestroy).toHaveBeenCalled();
  expect(screen.queryByRole("document")).not.toBeInTheDocument();
});

it("keeps the original canvas visible when optional accessibility rendering fails safely", async () => {
  const { api } = fixture();
  mocks.textRender.mockRejectedValue(new Error("PRIVATE fixture parser detail"));
  render(<PdfViewer api={api} target={{ documentId: "doc", page: 1 }} onPage={vi.fn()} onBack={vi.fn()} />);
  await screen.findByText("Selectable text or PDF links could not be loaded. The original page remains visible.");
  expect(screen.getByRole("img", { name: "Original PDF page 1" })).toBeVisible();
  expect(document.body).not.toHaveTextContent("PRIVATE");
});

it("keeps delayed old text out of the newly selected original page", async () => {
  const { api } = fixture();
  let finish!: () => void;
  mocks.textRender.mockImplementationOnce(({ container }: { container: HTMLElement }) =>
    new Promise<void>((resolve) => { finish = () => { container.textContent = "STALE page one text"; resolve(); }; }));
  const props = { api, onPage: vi.fn(), onBack: vi.fn() };
  const view = render(<PdfViewer {...props} target={{ documentId: "doc", page: 1 }} />);
  await waitFor(() => expect(mocks.textRender).toHaveBeenCalledTimes(1));
  view.rerender(<PdfViewer {...props} target={{ documentId: "doc", page: 2 }} />);
  expect(screen.queryByRole("img", { name: "Original PDF page 1" })).not.toBeInTheDocument();
  const current = await screen.findByRole("document", { name: "Selectable original PDF text, page 2" });
  await waitFor(() => expect(current).toHaveTextContent("Embedded text fixture"));
  await act(async () => finish());
  expect(current).not.toHaveTextContent("STALE");
  expect(mocks.textCancel).toHaveBeenCalled();
});
