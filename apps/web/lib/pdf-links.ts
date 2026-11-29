import type { PDFDocumentProxy } from "pdfjs-dist";

export function safePdfUrl(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

function pageReference(value: unknown): value is { num: number; gen: number } {
  if (!value || typeof value !== "object") return false;
  const ref = value as Record<string, unknown>;
  return typeof ref.num === "number" && Number.isSafeInteger(ref.num) && ref.num > 0 &&
    typeof ref.gen === "number" && Number.isInteger(ref.gen) && ref.gen >= 0 && ref.gen <= 65535;
}

function destination(value: unknown): value is string | unknown[] {
  if (typeof value === "string") return value.length > 0 && value.length <= 1024;
  if (!Array.isArray(value) || value.length < 2 || value.length > 6) return false;
  const [ref, mode, ...coordinates] = value;
  const validRef = Number.isSafeInteger(ref) && ref >= 0 || pageReference(ref);
  const lengths: Record<string, number> = { XYZ: 5, Fit: 2, FitB: 2, FitH: 3, FitV: 3, FitR: 6, FitBH: 3, FitBV: 3 };
  return Boolean(validRef && mode && typeof mode === "object" && lengths[mode.name] === value.length &&
    coordinates.every((item) => item === null || typeof item === "number" && Number.isFinite(item)));
}

const PAGE_ACTIONS = new Set(["NextPage", "PrevPage", "FirstPage", "LastPage"]);

export function safePdfLinks(annotations: unknown[]): Record<string, unknown>[] {
  return annotations.flatMap<Record<string, unknown>>((value) => {
    if (!value || typeof value !== "object") return [];
    const item = value as Record<string, unknown>;
    // Only link overlays are interactive. Existing canvas rendering is unchanged;
    // forms, attachments and active actions do not run.
    if (item.annotationType !== 2 || !Array.isArray(item.rect) || item.rect.length !== 4 ||
      !item.rect.every((n) => typeof n === "number" && Number.isFinite(n))) return [];
    const clean = { ...item, actions: undefined, resetForm: undefined, attachment: undefined,
      setOCGState: undefined, unsafeUrl: undefined, url: undefined, action: undefined, dest: undefined };
    if (item.url) {
      const url = safePdfUrl(item.url);
      return url ? [{ ...clean, url }] : [];
    }
    if (item.dest && destination(item.dest)) return [{ ...clean, dest: item.dest }];
    if (typeof item.action === "string" && PAGE_ACTIONS.has(item.action)) return [{ ...clean, action: item.action }];
    return [];
  });
}

export async function pdfLinkService(pdf: PDFDocumentProxy, page: number, onPage: (page: number) => void,
                                     active: () => boolean) {
  const { EventBus, PDFLinkService } = await import("pdfjs-dist/web/pdf_viewer.mjs");
  function navigate(value: number) {
    if (active() && Number.isInteger(value) && value >= 1 && value <= pdf.numPages) onPage(value);
  }
  class ReaderLinks extends PDFLinkService {
    override addLinkAttributes(link: HTMLAnchorElement, value: string) {
      const url = safePdfUrl(value);
      if (!url) {
        link.removeAttribute("href"); link.setAttribute("aria-disabled", "true"); link.tabIndex = -1;
        return;
      }
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.referrerPolicy = "no-referrer";
      link.title = url;
    }
    override async goToDestination(value: string | unknown[]) {
      if (!active() || !destination(value)) return;
      try {
        const target: unknown = typeof value === "string" ? await pdf.getDestination(value) : value;
        if (!Array.isArray(target) || !destination(target)) return;
        const ref = target[0];
        const number = typeof ref === "number" ? ref + 1 : pageReference(ref) ? await pdf.getPageIndex(ref) + 1 : NaN;
        navigate(number);
      } catch { /* Invalid PDF destinations are inert; never log document data. */ }
    }
    override goToPage(value: number | string) {
      if (typeof value === "number" || /^[1-9][0-9]*$/.test(value)) navigate(Number(value));
    }
    override executeNamedAction(action: string) {
      if (action === "NextPage") navigate(page + 1);
      else if (action === "PrevPage") navigate(page - 1);
      else if (action === "FirstPage") navigate(1);
      else if (action === "LastPage") navigate(pdf.numPages);
    }
    override async executeSetOCGState() { /* Active visibility-changing actions are disabled. */ }
  }
  const service = new ReaderLinks({ eventBus: new EventBus(), externalLinkTarget: 2,
    externalLinkRel: "noopener noreferrer", ignoreDestinationZoom: true });
  service.setDocument(pdf);
  service.setViewer({ currentPageNumber: page, pagesRotation: 0, isInPresentationMode: false });
  return service;
}
