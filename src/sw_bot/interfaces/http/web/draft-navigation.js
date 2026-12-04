import {confirmAction} from "./app-confirmation.js";

/**
 * Guard full-page links on an editor page. Same-page navigation preserves the
 * draft in memory, and links opening a separate tab leave the editor intact.
 * The browser handles tab closing and reload when that lifecycle event is
 * available, since a page dialog cannot delay those commands.
 */
export function guardDraftNavigation(hasDraft, description) {
  let allowed = false;

  document.addEventListener("click", async (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey
        || event.shiftKey || event.altKey || !hasDraft()) return;
    const link = event.target.closest("a[href]");
    if (!link || link.hasAttribute("download") || (link.target && link.target !== "_self")) return;
    const destination = new URL(link.href);
    if (!/^https?:$/.test(destination.protocol)) return;
    if (destination.origin === location.origin && destination.pathname === location.pathname
        && destination.search === location.search && destination.hash) return;

    event.preventDefault();
    if (!await confirmAction({
      title: "Уйти со страницы?",
      description,
      confirmLabel: "Уйти со страницы",
      cancelLabel: "Остаться",
    })) return;
    allowed = true;
    location.assign(destination.href);
  });

  window.addEventListener("beforeunload", (event) => {
    if (allowed || !hasDraft()) return;
    event.preventDefault();
    event.returnValue = "";
  });
  window.addEventListener("pageshow", () => { allowed = false; });
}
