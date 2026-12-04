import {apiRequest} from "./telegram.js";

const panels = [
  ["player", "Игрок", "/app/player"],
  ["admin", "Админка", "/app/admin"],
];

const switcher = document.querySelector("[data-workspace-switch]");

async function updateSwitch() {
  switcher.hidden = true;
  try {
    const allowed = await (await apiRequest("/app/player/workspaces")).json();
    if (!allowed.player || !allowed.admin) return;
    const links = panels.map(([id, label, url]) => {
      const current = id === switcher.dataset.workspaceSwitch;
      const control = document.createElement(current ? "span" : "a");
      control.textContent = label;
      if (current) control.setAttribute("aria-current", "true");
      else control.href = url;
      return control;
    });
    switcher.replaceChildren(...links);
    switcher.hidden = false;
  } catch {
    // Authorization errors are handled by the active panel.
  }
}

if (switcher) {
  updateSwitch();
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) updateSwitch();
  });
}
