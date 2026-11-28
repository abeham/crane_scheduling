// Theme: the auto / light / dark toggle and the CSS tokens as plain values for the canvases.
import { store } from "./store.js";

const MODES = ["auto", "light", "dark"];
let mode = "auto";
export const T = {};               // token name -> value, refreshed on every theme change

function read() {
  const cs = getComputedStyle(document.documentElement);
  for (const k of ["surface", "page", "ink", "ink2", "muted", "grid", "axis", "border", "zone",
    "critical", "warning", "good", "c0", "c1", "c2", "c3", "c4"]) {
    T[k] = cs.getPropertyValue("--" + k).trim();
  }
  T.dark = document.documentElement.dataset.theme === "dark" ||
    (mode === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
}

export function craneColor(c) { return T["c" + (c % 5)]; }

// a colour with an alpha, for #rrggbb tokens
export function alpha(hex, a) {
  if (!hex || hex[0] !== "#" || hex.length < 7) return hex;
  const n = parseInt(hex.slice(1, 7), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

function apply() {
  if (mode === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = mode;
  read();
  const b = document.getElementById("theme-btn");
  if (b) b.textContent = "◐ " + mode;
  store.set({ theme: store.s.theme + 1 });
}

export function initTheme() {
  try { mode = localStorage.getItem("crane-theme") || "auto"; } catch { mode = "auto"; }
  if (!MODES.includes(mode)) mode = "auto";
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", apply);
  document.getElementById("theme-btn").addEventListener("click", () => {
    mode = MODES[(MODES.indexOf(mode) + 1) % MODES.length];
    try { localStorage.setItem("crane-theme", mode); } catch { /* private mode */ }
    apply();
  });
  apply();
}
