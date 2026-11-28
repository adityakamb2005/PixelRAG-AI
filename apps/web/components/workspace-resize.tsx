"use client";
import { useEffect, useId, useRef, useState, type PointerEvent, type RefObject } from "react";
import { desktopWorkspaceMatches } from "@/lib/use-desktop-workspace";

const PREFERENCE_KEY = "pixelrag-pane-widths";
const GUTTERS = 16;
type Widths = { library: number; sources: number | null };

export function useWorkspaceWidths(container: RefObject<HTMLDivElement | null>, onDesktop: () => void) {
  const [available, setAvailable] = useState(1280);
  const [preferences, setPreferences] = useState<Widths>({ library: 240, sources: null });
  useEffect(() => {
    try {
      const raw = localStorage.getItem(PREFERENCE_KEY);
      if (!raw || raw.length > 128) return;
      const value: unknown = JSON.parse(raw);
      if (!value || typeof value !== "object" || Array.isArray(value)) return;
      const stored = value as Record<string, unknown>;
      const library = typeof stored.library === "number" && Number.isFinite(stored.library) &&
        stored.library >= 200 && stored.library <= 320 ? stored.library : 240;
      const sources = typeof stored.sources === "number" && Number.isFinite(stored.sources) &&
        stored.sources >= 400 ? stored.sources : null;
      // Local preferences must hydrate after the deterministic server layout.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setPreferences({ library, sources });
    } catch { /* Storage may be disabled; resizing still works in memory. */ }
  }, []);
  useEffect(() => {
    const element = container.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (!width || !Number.isFinite(width)) return;
      setAvailable(Math.floor(width));
      if (width >= 200 + 360 + 400 + GUTTERS && desktopWorkspaceMatches()) onDesktop();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [container, onDesktop]);
  const fits = available >= 200 + 360 + 400 + GUTTERS;
  const libraryMax = Math.min(320, Math.max(200, available - 360 - 400 - GUTTERS));
  const library = Math.min(libraryMax, Math.max(200, Math.round(preferences.library)));
  const sourcesMax = Math.max(400, available - library - 360 - GUTTERS);
  const sources = Math.round(Math.min(sourcesMax, Math.max(400, preferences.sources ?? available * 0.42)));
  function resize(pane: "library" | "sources", width: number) {
    const value = Math.round(Math.min(pane === "library" ? libraryMax : sourcesMax,
      Math.max(pane === "library" ? 200 : 400, width)));
    const next = { library, sources, [pane]: value };
    setPreferences(next);
    try { localStorage.setItem(PREFERENCE_KEY, JSON.stringify(next)); }
    catch { /* Do not turn a preference-storage failure into a workspace error. */ }
  }
  return { fits, library, libraryMax, sources, sourcesMax, resize };
}

export function PaneSeparator({ pane, value, minimum, maximum, onResize }: {
  pane: "library" | "sources";
  value: number;
  minimum: number;
  maximum: number;
  onResize: (value: number) => void;
}) {
  const hint = useId();
  const drag = useRef<{ id: number; start: number; value: number } | null>(null);
  const direction = pane === "library" ? 1 : -1;
  function end(event: PointerEvent<HTMLDivElement>) {
    if (drag.current?.id !== event.pointerId) return;
    drag.current = null;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId);
  }
  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label={pane === "library" ? "Resize document library" : "Resize source viewer"}
      aria-controls={pane === "library" ? "document-library" : "sources"}
      aria-describedby={hint}
      aria-orientation="vertical"
      aria-valuemin={minimum}
      aria-valuemax={maximum}
      aria-valuenow={Math.round(value)}
      aria-valuetext={`${Math.round(value)} pixels`}
      className="relative cursor-col-resize touch-none bg-card outline-none before:absolute before:inset-y-0 before:left-1/2 before:w-px before:bg-input hover:before:bg-primary focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      onKeyDown={(event) => {
        const step = event.shiftKey ? 64 : 16;
        if (event.key === "Home") onResize(minimum);
        else if (event.key === "End") onResize(maximum);
        else if (event.key === "ArrowLeft") onResize(value - step * direction);
        else if (event.key === "ArrowRight") onResize(value + step * direction);
        else return;
        event.preventDefault();
      }}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.preventDefault();
        event.currentTarget.focus();
        drag.current = { id: event.pointerId, start: event.clientX, value };
        event.currentTarget.setPointerCapture?.(event.pointerId);
      }}
      onPointerMove={(event) => {
        if (drag.current?.id === event.pointerId)
          onResize(drag.current.value + (event.clientX - drag.current.start) * direction);
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={() => { drag.current = null; }}
    >
      {/* Existing header insets reserve this 44px hit target beside the narrow
          gutter: library 16px, chat 24px and source 20px. It avoids header controls. */}
      <span
        data-resize-hit
        aria-hidden="true"
        className="absolute top-2.5 z-10 cursor-col-resize touch-none"
        style={{ left: pane === "library" ? -16 : -18, width: 44, height: 44 }}
      >
        <span className="absolute left-1/2 top-1/2 h-6 w-1 -translate-x-1/2 -translate-y-1/2 rounded-full bg-input" />
      </span>
      <span className="sr-only" id={hint}>Use Left and Right arrows to resize; hold Shift for larger steps. Home and End select the minimum and maximum.</span>
    </div>
  );
}
