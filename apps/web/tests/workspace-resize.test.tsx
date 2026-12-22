import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { useRef } from "react";
import { PaneSeparator, useWorkspaceWidths } from "@/components/workspace-resize";

const KEY = "pixelrag-pane-widths";
const desktop = vi.fn();
function Layout() {
  const container = useRef<HTMLDivElement>(null);
  const widths = useWorkspaceWidths(container, desktop);
  return <div ref={container} style={{ gridTemplateColumns: `${widths.library}px 8px minmax(360px, 1fr) 8px ${widths.sources}px` }}>
    <aside id="document-library">Library</aside>
    <PaneSeparator pane="library" value={widths.library} minimum={200} maximum={widths.libraryMax} onResize={(value) => widths.resize("library", value)} />
    <section>Conversation</section>
    <PaneSeparator pane="sources" value={widths.sources} minimum={400} maximum={widths.sourcesMax} onResize={(value) => widths.resize("sources", value)} />
    <section id="sources">Original source</section>
  </div>;
}

beforeEach(() => {
  localStorage.removeItem(KEY);
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches: true }));
  vi.stubGlobal("ResizeObserver", class {
    constructor(private callback: ResizeObserverCallback) {}
    observe() { this.callback([{ contentRect: { width: 1536 } } as ResizeObserverEntry], this as unknown as ResizeObserver); }
    disconnect() {}
  });
  vi.stubGlobal("PointerEvent", class extends MouseEvent {
    readonly pointerId: number;
    constructor(type: string, options: PointerEventInit = {}) { super(type, options); this.pointerId = options.pointerId ?? 1; }
  });
});

it("resizes both panes by keyboard within their bounds and keeps room for conversation", async () => {
  render(<Layout />);
  const library = screen.getByRole("separator", { name: "Resize document library" });
  const sources = screen.getByRole("separator", { name: "Resize source viewer" });
  expect(library).toHaveAttribute("aria-controls", "document-library");
  expect(sources).toHaveAttribute("aria-controls", "sources");
  library.focus();
  await userEvent.keyboard("{Home}");
  expect(library).toHaveAttribute("aria-valuenow", "200");
  await userEvent.keyboard("{ArrowLeft}");
  expect(library).toHaveAttribute("aria-valuenow", "200");
  await userEvent.keyboard("{End}");
  expect(library).toHaveAttribute("aria-valuenow", "320");
  sources.focus();
  await userEvent.keyboard("{Home}{ArrowLeft}");
  expect(sources).toHaveAttribute("aria-valuenow", "416");
  await userEvent.keyboard("{ArrowRight}");
  expect(sources).toHaveAttribute("aria-valuenow", "400");
  await userEvent.keyboard("{Shift>}{ArrowLeft}{/Shift}");
  expect(sources).toHaveAttribute("aria-valuenow", "464");
  await userEvent.keyboard("{End}");
  expect(1536 - Number(library.getAttribute("aria-valuenow")) - Number(sources.getAttribute("aria-valuenow")) - 16).toBe(360);
});

it("persists only numeric pane preferences and restores them after remount", async () => {
  localStorage.setItem(KEY, JSON.stringify({ library: 280, sources: 650, ignored: "private-fixture" }));
  const view = render(<Layout />);
  const library = screen.getByRole("separator", { name: "Resize document library" });
  await waitFor(() => expect(library).toHaveAttribute("aria-valuenow", "280"));
  library.focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual({ library: 296, sources: 650 });
  view.unmount();
  render(<Layout />);
  expect(screen.getByRole("separator", { name: "Resize document library" })).toHaveAttribute("aria-valuenow", "296");
});

it.each([1000, null])("keeps the source preference %s when resizing the library", async (sources) => {
  localStorage.setItem(KEY, JSON.stringify({ library: 240, sources }));
  render(<Layout />);
  const library = screen.getByRole("separator", { name: "Resize document library" });
  library.focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(library).toHaveAttribute("aria-valuenow", "256");
  expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual({ library: 256, sources });
});

it.each(["not JSON", JSON.stringify({ library: -10, sources: "private-fixture" }), "x".repeat(129)])(
  "safely ignores invalid stored preferences %s", (stored) => {
    localStorage.setItem(KEY, stored);
    render(<Layout />);
    expect(screen.getByRole("separator", { name: "Resize document library" })).toHaveAttribute("aria-valuenow", "240");
    expect(screen.getByRole("separator", { name: "Resize source viewer" })).toHaveAttribute("aria-valuenow", "645");
  },
);

it("keeps resizing functional when browser preference storage is unavailable", async () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Fixture storage denied"); });
  render(<Layout />);
  const library = screen.getByRole("separator", { name: "Resize document library" });
  library.focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(library).toHaveAttribute("aria-valuenow", "256");
});

it("captures the active pointer, clamps dragging, and stops resizing on cancellation", () => {
  render(<Layout />);
  const library = screen.getByRole("separator", { name: "Resize document library" });
  const capture = vi.fn(), release = vi.fn();
  Object.defineProperties(library, {
    setPointerCapture: { value: capture }, hasPointerCapture: { value: () => true }, releasePointerCapture: { value: release },
  });
  const hit = library.querySelector("[data-resize-hit]")!;
  expect(hit).toHaveStyle({ width: "44px", height: "44px" });
  fireEvent.pointerDown(hit, { pointerId: 7, button: 0, clientX: 200 });
  expect(capture).toHaveBeenCalledWith(7);
  fireEvent.pointerMove(library, { pointerId: 99, clientX: 400 });
  expect(library).toHaveAttribute("aria-valuenow", "240");
  fireEvent.pointerMove(library, { pointerId: 7, clientX: 500 });
  expect(library).toHaveAttribute("aria-valuenow", "320");
  fireEvent.pointerCancel(library, { pointerId: 7 });
  expect(release).toHaveBeenCalledWith(7);
  fireEvent.pointerMove(library, { pointerId: 7, clientX: 100 });
  expect(library).toHaveAttribute("aria-valuenow", "320");
});
