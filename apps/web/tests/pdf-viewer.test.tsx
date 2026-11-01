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
