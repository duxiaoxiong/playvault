/** Centralized top-layer overlay stack: Esc handling, scroll lock, background inert, focus return. */

const stack = [];
let keyListenerBound = false;

function syncPageGuards() {
  const hasAny = stack.length > 0;
  const hasLightbox = stack.some((item) => item.isLightbox);
  const appShell = document.querySelector(".app-shell");
  const heroBg = document.getElementById("hero-backdrop");

  if (appShell) appShell.inert = hasAny;
  if (heroBg) heroBg.inert = hasAny;
  document.body.classList.toggle("modal-scroll-lock", hasAny);
  document.body.classList.toggle("has-lightbox", hasLightbox);
}

function onGlobalKeyDown(e) {
  if (!stack.length) return;
  const top = stack[stack.length - 1];
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopImmediatePropagation();
    top.onClose?.();
    return;
  }
  if (e.key === "Tab" && top.container) {
    const focusable = Array.from(
      top.container.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    ).filter((el) => el.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }
}

export function pushOverlay({ id, container = null, isLightbox = false, onClose }) {
  if (!keyListenerBound) {
    document.addEventListener("keydown", onGlobalKeyDown, true);
    keyListenerBound = true;
  }
  const existingIdx = stack.findIndex((item) => item.id === id);
  const prevFocus = existingIdx >= 0 ? stack[existingIdx].prevFocus : document.activeElement;
  if (existingIdx >= 0) stack.splice(existingIdx, 1);

  stack.push({ id, container, isLightbox, onClose, prevFocus });
  syncPageGuards();
}

export function updateOverlayContainer(id, container) {
  const entry = stack.find((item) => item.id === id);
  if (entry) entry.container = container;
}

export function removeOverlay(id) {
  const idx = stack.findIndex((item) => item.id === id);
  if (idx < 0) return;
  const [removed] = stack.splice(idx, 1);
  syncPageGuards();
  if (!stack.length && removed?.prevFocus && typeof removed.prevFocus.focus === "function") {
    try {
      removed.prevFocus.focus({ preventScroll: true });
    } catch {
      // element may no longer be in DOM
    }
  }
}

export function hasActiveOverlay() {
  return stack.length > 0;
}

export function closeTopOverlay() {
  if (!stack.length) return false;
  const top = stack[stack.length - 1];
  top.onClose?.();
  return true;
}
