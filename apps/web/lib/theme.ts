// The saved color scheme (docs/decisions/0038-frame-and-formatting.md). A plain module, so the
// server layout can read THEME_SCRIPT; components/ThemeToggle.tsx is "use client" (K-270).
export const THEME_KEY = "kestrel-theme";

/** Runs in <head> before first paint, so a saved choice never flashes the other scheme. */
export const THEME_SCRIPT = `try{var t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;
