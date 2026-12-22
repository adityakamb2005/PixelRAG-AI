"use client";
import { useEffect, useRef, useState } from "react";
import type {
  PDFDocumentLoadingTask,
  PDFDocumentProxy,
  RenderTask,
  TextLayer,
  AnnotationLayer,
} from "pdfjs-dist";
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Download,
  FileSearch,
  FileText,
  Loader2,
  RefreshCw,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  ApiClient,
  errorMessage,
  isAbort,
  type DocumentRecord,
  type SignedAsset,
} from "@/lib/api/client";
import type { SourceTarget } from "@/components/workspace";
import { pdfLinkService, safePdfLinks } from "@/lib/pdf-links";

const PDF_BYTE_LIMIT = 52_428_800;

async function readPdf(response: Response): Promise<Uint8Array> {
  const length = response.headers.get("content-length");
  if (length && Number(length) > PDF_BYTE_LIMIT) {
    await response.body?.cancel();
    throw new Error("Source exceeds PDF limit");
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Source body is unavailable");
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > PDF_BYTE_LIMIT) {
        await reader.cancel();
        throw new Error("Source exceeds PDF limit");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const data = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    data.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return data;
}

export function PdfViewer({
  api,
  target,
  document: record,
  onPage,
  onBack,
}: {
  api: ApiClient;
  target: SourceTarget | null;
  document?: DocumentRecord;
  onPage: (page: number) => void;
  onBack: () => void;
}) {
  const [loadedSource, setLoadedSource] = useState<{ key: string; pdf: PDFDocumentProxy } | null>(null);
  const [asset, setAsset] = useState<SignedAsset | null>(null);
  const [loading, setLoading] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState("");
  const [layerError, setLayerError] = useState("");
  const [renderedKey, setRenderedKey] = useState("");
  const [zoom, setZoom] = useState(1);
  const [reload, setReload] = useState(0);
  const [width, setWidth] = useState(500);
  const canvas = useRef<HTMLCanvasElement>(null);
  const pageFrame = useRef<HTMLDivElement>(null);
  const textHost = useRef<HTMLDivElement>(null);
  const annotationHost = useRef<HTMLDivElement>(null);
  const pageChange = useRef(onPage);
  const container = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const selectedId = target?.documentId;
  const page = target?.page ?? 1;
  const citedPageId = target?.pageId;
  const citedPageNumber = citedPageId ? page : undefined;
  const unavailable = record && record.status !== "ready";
  const sourceKey = `${selectedId}/${citedPageId ?? ""}/${citedPageNumber ?? ""}/${reload}`;
  const pdf = loadedSource?.key === sourceKey ? loadedSource.pdf : null;
  const renderKey = `${sourceKey}/${page}/${width}/${zoom}`;
  useEffect(() => { pageChange.current = onPage; }, [onPage]);
  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const observer = new ResizeObserver((entries) => {
      setWidth(entries[0]?.contentRect.width ?? 500);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (!target?.citationId) return;
    heading.current?.focus();
  }, [target?.citationId]);
  useEffect(() => {
    let cancelled = false;
    let loadingTask: PDFDocumentLoadingTask | undefined;
    const abort = new AbortController();
    // Reset the prior imperative PDF.js resource while its replacement loads.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoadedSource(null);
    setAsset(null);
    setError("");
    if (!selectedId || unavailable) {
      setLoading(false);
      return;
    }
    setLoading(true);
    async function load() {
      if (citedPageId) {
        const pages = await api.pages(selectedId!);
        if (
          !pages.items.some(
            (item) =>
              item.id === citedPageId && item.page_number === citedPageNumber,
          )
        )
          throw new Error("Citation source is unavailable");
      }
      let signed: SignedAsset | undefined;
      let data: Uint8Array | undefined;
      for (let attempt = 0; attempt < 2; attempt++) {
        signed = await api.asset(selectedId!);
        const expiry = Date.parse(signed.expires_at);
        if (signed.content_type !== "application/pdf" || !Number.isFinite(expiry))
          throw new Error("Invalid source");
        if (expiry <= Date.now()) {
          if (attempt === 0) continue;
          throw new Error("Expired source");
        }
        const url = new URL(signed.url);
        if (
          url.username || url.password ||
          (url.protocol !== "https:" && !(url.protocol === "http:" &&
            ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)))
        ) throw new Error("Invalid source URL");
        const response = await fetch(signed.url, {
          cache: "no-store",
          credentials: "omit",
          redirect: "error",
          referrerPolicy: "no-referrer",
          signal: AbortSignal.any([abort.signal, AbortSignal.timeout(60_000)]),
        });
        if (!response.ok) {
          await response.body?.cancel();
          if (attempt === 0 && [401, 403].includes(response.status)) continue;
          throw new Error("Source could not be downloaded");
        }
        data = await readPdf(response);
        break;
      }
      if (!signed || !data) throw new Error("Source is unavailable");
      const pdfjs = await import("pdfjs-dist");
      pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
      // PDF.js 6.4 has no isEvalSupported option/dynamic-eval renderer path.
      // Document scripting is not enabled; interactive layers below disable actions/forms.
      loadingTask = pdfjs.getDocument({
        data,
        enableXfa: false,
        disableAutoFetch: true,
      });
      const loaded = await loadingTask.promise;
      if (cancelled) {
        await loadingTask.destroy();
        return;
      }
      setLoadedSource({ key: sourceKey, pdf: loaded });
      setAsset(signed);
    }
    load()
      .catch((err) => {
        if (!cancelled && !isAbort(err))
          setError(
            err instanceof Error && err.name === "PasswordException"
              ? "This PDF is password protected and cannot be displayed."
              : err instanceof Error && err.name === "ApiError"
                ? errorMessage(err)
                : "This source could not be opened. Refresh the source to request a new link.",
          );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      abort.abort();
      void loadingTask?.destroy();
    };
  }, [api, selectedId, unavailable, reload, citedPageId, citedPageNumber, sourceKey]);
  useEffect(() => {
    if (!asset) return;
    const delay = Math.max(
      1000,
      new Date(asset.expires_at).getTime() - Date.now() - 30_000,
    );
    const timer = setTimeout(
      () => setReload((value) => value + 1),
      Math.min(delay, 270_000),
    );
    return () => clearTimeout(timer);
  }, [asset]);
  useEffect(() => {
    const textContainer = textHost.current;
    const annotationContainer = annotationHost.current;
    if (!pdf || !canvas.current || !textContainer || !annotationContainer || width < 50) return;
    let cancelled = false;
    let task: RenderTask | undefined;
    let textTask: TextLayer | undefined;
    let annotationTask: AnnotationLayer | undefined;
    let textNode: HTMLDivElement | undefined;
    let annotationNode: HTMLDivElement | undefined;
    setRendering(true);
    setLayerError("");
    async function render(textContainer: HTMLDivElement, annotationContainer: HTMLDivElement) {
      // A stale or inconsistent source must never display a different page under
      // the cited page number. PDF.js and citation metadata use one-based pages.
      if (!Number.isInteger(page) || page < 1 || page > pdf!.numPages)
        throw new Error("Selected page is absent from the original PDF");
      const source = await pdf!.getPage(page);
      if (cancelled || !canvas.current) return;
      const natural = source.getViewport({ scale: 1 });
      const scale = Math.min(3, ((width - 40) / natural.width) * zoom);
      const viewport = source.getViewport({ scale });
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      const element = canvas.current;
      element.width = Math.floor(viewport.width * ratio);
      element.height = Math.floor(viewport.height * ratio);
      element.style.width = `${viewport.width}px`;
      element.style.height = `${viewport.height}px`;
      const frame = pageFrame.current;
      if (!frame) return;
      frame.style.width = `${viewport.width}px`;
      frame.style.height = `${viewport.height}px`;
      frame.style.setProperty("--total-scale-factor", String(viewport.scale * source.userUnit));
      frame.style.setProperty("--scale-round-x", "1px");
      frame.style.setProperty("--scale-round-y", "1px");
      task = source.render({
        canvas: element,
        viewport,
        transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined,
      });
      await task.promise;
      if (cancelled) return;
      setRenderedKey(renderKey);
      try {
        const pdfjs = await import("pdfjs-dist");
        if (cancelled) return;
        // Each render owns fresh nodes. A delayed previous task may only mutate
        // detached nodes, never text/links labelled as the newly selected page.
        textNode = document.createElement("div");
        textNode.className = "textLayer";
        annotationNode = document.createElement("div");
        annotationNode.className = "annotationLayer";
        textContainer.replaceChildren(textNode);
        annotationContainer.replaceChildren(annotationNode);
        textTask = new pdfjs.TextLayer({ textContentSource: source.streamTextContent({ includeMarkedContent: true }),
          container: textNode, viewport });
        await textTask.render();
        if (cancelled) return;
        const [annotations, links] = await Promise.all([
          source.getAnnotations({ intent: "display" }),
          pdfLinkService(pdf!, page, (number) => {
            pageChange.current(number);
            heading.current?.focus({ preventScroll: true });
          }, () => !cancelled),
        ]);
        if (cancelled) return;
        const annotationViewport = viewport.clone({ dontFlip: true });
        annotationTask = new pdfjs.AnnotationLayer({ div: annotationNode, viewport: annotationViewport, page: source,
          linkService: links, annotationStorage: undefined, accessibilityManager: undefined, annotationCanvasMap: undefined,
          annotationEditorUIManager: undefined, structTreeLayer: undefined, commentManager: undefined });
        await annotationTask.render({ div: annotationNode, viewport: annotationViewport, page: source,
          annotations: safePdfLinks(annotations), linkService: links, renderForms: false, enableScripting: false, hasJSActions: false });
        if (!cancelled) {
          for (const link of annotationNode.querySelectorAll("a")) {
            if (!link.textContent?.trim() && !link.getAttribute("aria-label"))
              link.setAttribute("aria-label", link.title || "Go to linked PDF page");
          }
        }
      } catch {
        if (!cancelled) setLayerError("Selectable text or PDF links could not be loaded. The original page remains visible.");
      }
    }
    render(textContainer, annotationContainer)
      .catch((err) => {
        if (!cancelled && err?.name !== "RenderingCancelledException")
          setError(
            "This page could not be rendered. Try refreshing the source.",
          );
      })
      .finally(() => {
        if (!cancelled) setRendering(false);
      });
    return () => {
      cancelled = true;
      task?.cancel();
      textTask?.cancel();
      annotationTask?.destroy();
      if (textNode && textContainer.firstChild === textNode) textContainer.replaceChildren();
      if (annotationNode && annotationContainer.firstChild === annotationNode) annotationContainer.replaceChildren();
    };
  }, [pdf, page, width, zoom, renderKey]);
  return (
    <>
      <div className="flex h-16 shrink-0 items-center gap-3 border-b bg-card/70 px-5">
        <span className="grid size-8 place-items-center rounded-lg border bg-card">
          <FileText className="size-4 text-muted-foreground" />
        </span>
        <div className="min-w-0 flex-1">
          <h2
            ref={heading}
            tabIndex={-1}
            className="truncate text-sm font-semibold outline-none"
          >
            {record?.title || (target ? "Original document" : "Source viewer")}
          </h2>
          <p className="text-xs text-muted-foreground">
            {target?.citationId
              ? `Cited evidence · page ${page}`
              : target
                ? "Original PDF"
                : "The evidence, in full view"}
          </p>
        </div>
        {asset && pdf && (
          <Button variant="ghost" size="icon" asChild>
            <a
              href={asset.url}
              target="_blank"
              rel="noopener noreferrer"
              referrerPolicy="no-referrer"
              aria-label="Open original PDF"
            >
              <Download />
            </a>
          </Button>
        )}
      </div>
      {selectedId && !unavailable && (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b bg-card/50 px-3 py-2">
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="icon"
              className="size-8 max-md:size-11 pointer-coarse:size-11"
              aria-label="Previous page"
              onClick={() => onPage(page - 1)}
              disabled={page <= 1 || !pdf}
            >
              <ChevronLeft />
            </Button>
            <label className="flex items-center gap-1 text-xs text-muted-foreground">
              Page{" "}
              <input
                aria-label="PDF page number"
                type="number"
                min={1}
                max={pdf?.numPages || 100}
                value={page}
                className="h-7 w-11 rounded border border-input bg-card px-1 text-center text-foreground max-md:h-11 pointer-coarse:h-11"
                onChange={(event) => {
                  const next = Number(event.target.value);
                  if (
                    Number.isInteger(next) &&
                    next >= 1 &&
                    next <= (pdf?.numPages || 100)
                  )
                    onPage(next);
                }}
              />
              of {pdf?.numPages || "–"}
            </label>
            <Button
              variant="ghost"
              size="icon"
              className="size-8 max-md:size-11 pointer-coarse:size-11"
              aria-label="Next page"
              onClick={() => onPage(page + 1)}
              disabled={!pdf || page >= pdf.numPages}
            >
              <ChevronRight />
            </Button>
          </div>
          <div className="flex items-center gap-0.5">
            <Button
              variant="ghost"
              size="icon"
              className="size-8 max-md:size-11 pointer-coarse:size-11"
              aria-label="Zoom out"
              onClick={() => setZoom((value) => Math.max(0.5, value - 0.25))}
              disabled={zoom <= 0.5}
            >
              <ZoomOut />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="h-8 px-1.5 text-[11px] max-md:min-h-11 max-md:min-w-11 pointer-coarse:min-h-11 pointer-coarse:min-w-11"
              onClick={() => setZoom(1)}
              aria-label="Fit page width"
            >
              {Math.round(zoom * 100)}%
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="size-8 max-md:size-11 pointer-coarse:size-11"
              aria-label="Zoom in"
              onClick={() => setZoom((value) => Math.min(2, value + 0.25))}
              disabled={zoom >= 2}
            >
              <ZoomIn />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="size-8 max-md:size-11 pointer-coarse:size-11"
              aria-label="Refresh source"
              onClick={() => setReload((value) => value + 1)}
            >
              <RefreshCw />
            </Button>
          </div>
        </div>
      )}
      <div
        ref={container}
        className="relative min-h-0 flex-1 overflow-auto p-5"
      >
        {!selectedId ? (
          <div className="flex h-full flex-col items-center justify-center px-6 text-center">
            <div className="relative mb-6">
              <div className="absolute inset-0 -rotate-12 rounded-xl border bg-card/60" />
              <div className="relative grid h-24 w-20 place-items-center rounded-xl border bg-card shadow-sm">
                <FileSearch className="size-8 text-muted-foreground/70" />
              </div>
            </div>
            <h3 className="text-sm font-semibold">
              Every answer has a source.
            </h3>
            <p className="mt-2 max-w-[230px] text-xs leading-5 text-muted-foreground">
              Open a document or click an answer&apos;s citation to see the original
              page here.
            </p>
          </div>
        ) : unavailable ? (
          <div className="flex h-full flex-col items-center justify-center text-center">
            <Loader2
              className={
                record?.status === "failed"
                  ? "mb-4 size-6 text-destructive"
                  : "mb-4 size-6 animate-spin text-muted-foreground"
              }
            />
            <p className="text-sm font-medium">
              {record?.status === "failed"
                ? "Processing failed"
                : record?.status === "deleting"
                  ? "Source is being deleted"
                  : "Your document is being prepared"}
            </p>
            <p className="mt-2 max-w-xs text-xs text-muted-foreground">
              {record?.status === "failed"
                ? "Retry processing from your library or upload another PDF."
                : "Original pages become available when visual indexing is ready."}
            </p>
          </div>
        ) : error ? (
          <div className="flex h-full flex-col items-center justify-center text-center">
            <p role="alert" className="max-w-xs text-sm text-muted-foreground">
              {error}
            </p>
            <Button
              variant="outline"
              size="sm"
              className="mt-4"
              onClick={() => setReload((value) => value + 1)}
            >
              <RefreshCw />
              Refresh source
            </Button>
          </div>
        ) : (
          <>
            {loading && (
              <p
                role="status"
                className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground"
              >
                <Loader2 className="size-4 animate-spin" />
                Opening original PDF…
              </p>
            )}
            <div ref={pageFrame} hidden={!pdf || loading || renderedKey !== renderKey} className="relative mx-auto bg-white shadow-md">
              <canvas ref={canvas} aria-label={`Original PDF page ${page}${record ? ` of ${record.title}` : ""}`} role="img" />
              <div ref={textHost} className="absolute inset-0" role="document" aria-label={`Selectable original PDF text, page ${page}`} />
              <div ref={annotationHost} className="pointer-events-none absolute inset-0" role="group" aria-label={`PDF link annotations, page ${page}`} />
            </div>
            {layerError && <p role="status" className="mt-3 text-xs text-muted-foreground">{layerError}</p>}
            <p className="sr-only" aria-live="polite">{renderedKey === renderKey && pdf ? `Original PDF page ${page} of ${pdf.numPages}` : ""}</p>
            {rendering && !loading && (
              <span
                role="status"
                className="absolute right-7 top-7 rounded-full bg-card p-2 shadow"
              >
                <Loader2 className="size-4 animate-spin text-muted-foreground" />
                <span className="sr-only">Rendering page {page}</span>
              </span>
            )}
          </>
        )}
      </div>
      <footer className="flex h-10 shrink-0 items-center justify-between gap-2 border-t px-4 text-[10px] text-muted-foreground">
        <span>
          {target
            ? `Original source${target.pageId ? " · cited page" : ""}`
            : "Diagrams, details, and context preserved."}
        </span>
        <button
          onClick={onBack}
          className="flex items-center gap-1 text-primary xl:hidden"
        >
          <ArrowLeft className="size-3" />
          Back to chat
        </button>
      </footer>
    </>
  );
}
