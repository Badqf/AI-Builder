/* AI-Builder appearance controller. Loaded synchronously in <head> so the
   saved/system scheme is applied before first paint. No network, no deps. */
(() => {
  "use strict";

  const STORAGE_KEY = "ai-builder-theme";
  const root = document.documentElement;
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  const themeColorMeta = document.querySelector('meta[name="theme-color"]');

  function readPreference() {
    try {
      const value = window.localStorage.getItem(STORAGE_KEY);
      return value === "dark" || value === "light" ? value : null;
    } catch (_) {
      return null;
    }
  }

  function preferredTheme() {
    return readPreference() || (media.matches ? "dark" : "light");
  }

  function paintMeta() {
    if (themeColorMeta) themeColorMeta.setAttribute("content", root.dataset.theme === "dark" ? "#0a110e" : "#edf3ee");
  }

  function syncToggle() {
    const button = document.getElementById("theme-toggle");
    if (!button) return;
    const dark = root.dataset.theme === "dark";
    const action = dark ? "切换至亮色模式" : "切换至暗色模式";
    button.setAttribute("aria-label", action);
    button.title = action;
    const label = document.getElementById("theme-toggle-label");
    if (label) label.textContent = dark ? "亮色模式" : "暗色模式";
  }

  function applyTheme(theme, persist) {
    root.dataset.theme = theme;
    root.style.colorScheme = theme;
    if (persist) {
      try { window.localStorage.setItem(STORAGE_KEY, theme); } catch (_) { /* private mode: still switches for this page */ }
    }
    paintMeta();
    syncToggle();
  }

  // Set the attribute immediately (head is parsed before <body> exists).
  applyTheme(preferredTheme(), false);

  document.addEventListener("DOMContentLoaded", () => {
    syncToggle();
    const button = document.getElementById("theme-toggle");
    if (!button) return;
    button.addEventListener("click", () => {
      applyTheme(root.dataset.theme === "dark" ? "light" : "dark", true);
    });
  });

  // Until the visitor makes an explicit choice, follow live OS/browser changes.
  const onSystemChange = (event) => {
    if (!readPreference()) applyTheme(event.matches ? "dark" : "light", false);
  };
  if (typeof media.addEventListener === "function") media.addEventListener("change", onSystemChange);
  else if (typeof media.addListener === "function") media.addListener(onSystemChange);
})();
