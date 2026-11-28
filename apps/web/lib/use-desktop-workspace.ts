"use client";
import { useCallback, useSyncExternalStore } from "react";

const DESKTOP = "(min-width: 1280px)";
export const desktopWorkspaceMatches = () => window.matchMedia(DESKTOP).matches;
const serverSnapshot = () => false;

export function useDesktopWorkspace(onDesktop?: () => void): boolean {
  const subscribe = useCallback((notify: () => void) => {
    const media = window.matchMedia(DESKTOP);
    const change = () => {
      if (media.matches) onDesktop?.();
      notify();
    };
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, [onDesktop]);
  return useSyncExternalStore(subscribe, desktopWorkspaceMatches, serverSnapshot);
}
