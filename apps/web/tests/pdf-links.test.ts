import { expect, it, vi } from "vitest";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { pdfLinkService, safePdfLinks, safePdfUrl } from "@/lib/pdf-links";

vi.mock("pdfjs-dist/web/pdf_viewer.mjs", () => ({
  EventBus: class {},
  PDFLinkService: class { setDocument() {} setViewer() {} },
}));

it.each(["https://example.invalid/source", "http://localhost:3199/source"])("permits user-initiated HTTP links %s", (url) => {
  expect(safePdfUrl(url)).toBe(url);
});

it.each(["javascript:alert(1)", "data:text/html,private", "file:///private.pdf", "mailto:private@example.invalid",
  "https://user:password@example.invalid", "//example.invalid/source", "/relative-source"])("rejects unsafe PDF link %s", (url) => {
  expect(safePdfUrl(url)).toBeNull();
});

it("filters active annotations without changing safe link geometry or destinations", () => {
  const base = { annotationType: 2, rect: [1, 2, 30, 40] };
  const result = safePdfLinks([
    { ...base, id: "safe", url: "https://example.invalid/", actions: ["private-script"], resetForm: {} },
    { ...base, id: "internal", dest: [1, { name: "Fit" }] },
    { ...base, id: "page-action", action: "NextPage" },
    { ...base, id: "unsafe", url: "javascript:alert(1)" },
    { ...base, id: "attachment", attachment: { filename: "private.pdf" } },
    { ...base, id: "form", annotationType: 20, url: "https://example.invalid/" },
    { ...base, id: "bad-action", action: "Print" },
    { ...base, id: "bad-destination", dest: [-1, { name: "Fit" }] },
    { ...base, id: "bad-rect", rect: [NaN, 1, 2, 3], url: "https://example.invalid/" },
  ]);
  expect(result.map((item) => item.id)).toEqual(["safe", "internal", "page-action"]);
  expect(result[0]).toMatchObject({ rect: base.rect, url: "https://example.invalid/", actions: undefined, resetForm: undefined });
  expect(result[1].dest).toEqual([1, { name: "Fit" }]);
});

function fixture() {
  const methods = { numPages: 3, getDestination: vi.fn(), getPageIndex: vi.fn() };
  const onPage = vi.fn();
  return { methods, pdf: methods as unknown as PDFDocumentProxy, onPage };
}

it("maps zero-based and reference destinations to bounded one-based original pages", async () => {
  const { pdf, methods, onPage } = fixture();
  methods.getPageIndex.mockResolvedValue(2);
  methods.getDestination.mockResolvedValue([{ num: 5, gen: 0 }, { name: "Fit" }]);
  const service = await pdfLinkService(pdf, 2, onPage, () => true);
  await service.goToDestination([0, { name: "Fit" }]);
  await service.goToDestination("fixture-name");
  for (const value of [0, -1, 4, 1.5, "2junk"]) service.goToPage(value);
  service.executeNamedAction("Print");
  expect(onPage.mock.calls).toEqual([[1], [3]]);
});

it("does not let a delayed destination from a stale source change the current page", async () => {
  const { pdf, methods, onPage } = fixture();
  let active = true;
  let finish!: (value: unknown[]) => void;
  methods.getDestination.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  const service = await pdfLinkService(pdf, 1, onPage, () => active);
  const navigating = service.goToDestination("old-source-fixture");
  active = false;
  finish([1, { name: "Fit" }]);
  await navigating;
  expect(onPage).not.toHaveBeenCalled();
});

it("creates safe new-tab anchors without referrers and leaves unsafe links inert", async () => {
  const { pdf, onPage } = fixture();
  const service = await pdfLinkService(pdf, 1, onPage, () => true);
  const link = document.createElement("a");
  service.addLinkAttributes(link, "https://example.invalid/fixture");
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(link.referrerPolicy).toBe("no-referrer");
  service.addLinkAttributes(link, "javascript:alert(1)");
  expect(link).not.toHaveAttribute("href");
  expect(link).toHaveAttribute("aria-disabled", "true");
});
