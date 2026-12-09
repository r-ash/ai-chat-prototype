import { useSyncExternalStore } from "react";

const query = "(prefers-color-scheme: dark)";

/** Follows the OS light/dark setting, so charts re-render with the matching palette. */
export function usePrefersDark(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const media = window.matchMedia(query);
      media.addEventListener("change", onChange);
      return () => media.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
  );
}
