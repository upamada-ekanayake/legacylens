/** "Daylight" (default) / "Midnight Lab" theme. The class on <html> flips the palette in globals.css. */
export type Theme = "daylight" | "midnight";

const STORAGE_KEY = "legacylens-theme";
const EVENT = "legacylens-theme-change";

/** Inline in <head> so a stored Midnight preference applies before first paint (no flash). */
export const THEME_BOOT_SCRIPT = `try{if(localStorage.getItem("${STORAGE_KEY}")==="midnight")document.documentElement.classList.add("midnight")}catch(e){}`;

export function getTheme(): Theme {
  return document.documentElement.classList.contains("midnight") ? "midnight" : "daylight";
}

export function setTheme(theme: Theme): void {
  document.documentElement.classList.toggle("midnight", theme === "midnight");
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // storage unavailable (private mode): theme still applies for this session
  }
  window.dispatchEvent(new Event(EVENT));
}

export function subscribeTheme(callback: () => void): () => void {
  window.addEventListener(EVENT, callback);
  return () => window.removeEventListener(EVENT, callback);
}
