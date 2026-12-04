import {apiRequest} from "./telegram.js";

const endpoint = "/app/map/buildings";
const svgNamespace = "http://www.w3.org/2000/svg";
export const buildingKinds = {
  residence: ["Резиденция Каге", "M3 9h18L12 3 3 9Zm2 0v11h14V9M9 20v-6h6v6", "#f0d99c"],
  defensive: ["Защитные", "M12 3 5 6v6c0 4 3 7 7 9 4-2 7-5 7-9V6l-7-3ZM9 12l2 2 4-4", "#e7a5a9"],
  operational: ["Оперативные", "M9 5V3h6v2m-11 0h16v16H4zm5 8h6m-3-3v6", "#a9c7e2"],
  farm: ["Фермы", "M12 21V10m0 5C5 15 3 12 3 7c5 0 8 3 9 6m0 0c1-5 4-8 9-9 0 5-3 9-9 9", "#c5e0a6"],
  mine: ["Шахты", "M4 20 17 7M7 4c5-1 10 1 13 5l1 3M5 19l1 1", "#dfc1aa"],
  entertainment: ["Развлекательные", "M4 6c2 0 4 2 8 2s6-2 8-2v7c0 4-4 7-8 8-4-1-8-4-8-8Zm4 6h1m6 0h1m-7 4c2 2 4 2 6 0", "#ebafd7"],
  industrial: ["Промышленные", "M3 20v-9l6 3v-4l6 3V5h4l2 15H3Zm4-2h1m3 0h1m3 0h1", "#ffcb98"],
  special: ["Особые", "M12 3v5m0 8v5M3 12h5m8 0h5m-9-5 5 5-5 5-5-5 5-5Z", "#cbb7ea"],
  complex: ["Комплексы", "M3 20V9h5m8 1h5v10H3Zm5 0V4h8v16M11 8h2m-2 4h2m-2 4h2", "#b3c9cc"],
  other: ["Прочие", "m3 10 9-6 9 6m-16-1v11h14V9m-9 11v-6h4v6", "#d4d7de"],
};

function node(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(text, className = "atlas-button") {
  const element = node("button", className, text);
  element.type = "button";
  return element;
}

export function buildingIcon(code) {
  const [, drawing, color] = buildingKinds[code] || buildingKinds.other;
  const icon = document.createElementNS(svgNamespace, "svg");
  icon.setAttribute("class", "atlas-building-icon");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.style.color = color;
  const path = document.createElementNS(svgNamespace, "path");
  path.setAttribute("d", drawing);
  icon.append(path);
  return icon;
}

export function createBuildingsUI({filterHost, cellHost, dialog, update}) {
  const types = node("select");
  const filterLabel = node("label", "atlas-building-field", "Сооружения на карте");
  types.id = "map-building-filter";
  filterLabel.append(types);
  const toggle = button("Режим администратора");
  toggle.id = "map-building-admin";
  toggle.setAttribute("aria-pressed", "false");
  filterHost.append(filterLabel, toggle);

  const heading = node("h2");
  heading.id = "map-building-dialog-title";
  const close = button("Закрыть");
  close.autofocus = true;
  const dialogTitle = node("header", "atlas-building-dialog-title");
  dialogTitle.append(heading, close);
  const body = node("div", "atlas-building-dialog-body");
  dialog.append(dialogTitle, body);
  close.addEventListener("click", () => dialog.close());

  let state = null;
  let adminMode = false;
  let view = 0;
  let selectedFilter = "";
  let busy = false;
  const indexed = new Map();
  const permissions = new Map();
  const visibleVillages = new Map();

  function available(scene) {
    const layer = scene.interior ? "village" : "world";
    return indexed.get(layer + ":" + (scene.insideId ?? "")) ?? [];
  }

  function refreshFilters(scene) {
    const kinds = new Map(available(scene).map((item) => [item.typeCode, item.typeName]));
    if (scene.residence) kinds.set("residence", "Резиденция Каге");
    const options = [["", "Все типы"], ...[...kinds].sort((a, b) => a[1].localeCompare(b[1], "ru"))];
    if (!kinds.has(selectedFilter)) selectedFilter = "";
    types.replaceChildren(...options.map(([value, name]) => new Option(name, value)));
    types.value = selectedFilter;
    filterLabel.hidden = !kinds.size;
    toggle.hidden = !state?.canEditAll && (!permissions.size || (scene.interior && !permissions.has(scene.insideId)));
    filterHost.hidden = filterLabel.hidden && toggle.hidden;
    toggle.setAttribute("aria-pressed", String(adminMode));
  }

  function sceneChanged(scene) {
    refreshFilters(scene);
    if (dialog.open && !busy) dialog.close();
  }

  function accepting(scene, cell) {
    if (!adminMode || cell.surface !== "land") return false;
    if (scene.interior) {
      return Boolean(scene.insideId && (state?.canEditAll || permissions.has(scene.insideId)) &&
        !(scene.residence && scene.residence.key === scene.view.selectedKey));
    }
    return Boolean(scene.territories.get(cell.territoryId)?.kind === "country" &&
      (state?.canEditAll || state?.editableTerritories.includes(cell.territoryId)));
  }

  function filtered(scene) {
    const items = available(scene);
    const visible = scene.residence ? [scene.residence, ...items] : items;
    return selectedFilter ? visible.filter((item) => item.typeCode === selectedFilter) : visible;
  }

  async function load() {
    const response = await apiRequest(endpoint);
    state = await response.json();
    indexed.clear();
    for (const item of state.items) {
      const key = item.layer + ":" + (item.layer === "village" ? item.villageId : "");
      if (!indexed.has(key)) indexed.set(key, []);
      indexed.get(key).push(item);
    }
    permissions.clear();
    for (const village of state.editableVillages) permissions.set(village.id, village);
    visibleVillages.clear();
    for (const village of state.visibleVillages || state.editableVillages) visibleVillages.set(village.code, village);
  }

  function changed() {
    update();
  }

  types.addEventListener("change", () => {
    selectedFilter = types.value;
    changed();
  });
  toggle.addEventListener("click", () => {
    adminMode = !adminMode;
    toggle.setAttribute("aria-pressed", String(adminMode));
    changed();
  });

  function begin(title) {
    const attempt = ++view;
    heading.textContent = title;
    const status = node("p", "atlas-building-status", "Загружаем…");
    status.setAttribute("role", "status");
    body.replaceChildren(status);
    if (!dialog.open) dialog.showModal();
    return {status, attempt};
  }

  function message(status, text, failure = false) {
    status.textContent = text;
    status.setAttribute("role", failure ? "alert" : "status");
  }

  function failure(status, error, attempt) {
    if (view === attempt && dialog.open) message(status, error.message, true);
  }

  async function submit(action, control, status, attempt, after) {
    if (busy) return;
    busy = close.disabled = control.disabled = true;
    message(status, "");
    try {
      await action();
      await load();
      changed();
      if (view === attempt) after();
    } catch (error) {
      failure(status, error, attempt);
    } finally {
      busy = close.disabled = control.disabled = false;
    }
  }

  dialog.addEventListener("cancel", (event) => {
    if (busy) event.preventDefault();
  });

  function placeForm(data, scene, key, status, attempt) {
    if (data.building || !data.items.length) {
      message(status, data.building ? "На этой клетке уже есть сооружение." : "Нет сооружений, которые можно разместить на этой клетке.");
      return;
    }
    const options = node("select");
    options.name = "building";
    options.required = true;
    options.append(new Option("Выбрать сооружение", ""), ...data.items.map((row) =>
      new Option(row.name + " · " + row.typeName, row.id)));
    const label = node("label", "atlas-building-field", "Сооружение");
    label.append(options);
    const save = button("Разместить", "atlas-button primary");
    save.type = "submit";
    const form = node("form", "atlas-building-form");
    form.append(label, status, save);
    message(status, "");
    body.replaceChildren(form);
    options.focus();
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!options.value) return;
      submit(() => apiRequest(endpoint + "/" + options.value + "/placement", {
        method: "PUT", body: JSON.stringify({layer: scene.interior ? "village" : "world", cell: key}),
      }), save, status, attempt, () => dialog.close());
    });
  }

  async function openPlacement(scene, key) {
    const {status, attempt} = begin("Разместить сооружение");
    const params = new URLSearchParams({layer: scene.interior ? "village" : "world", cell: key});
    if (scene.interior) params.set("village_id", scene.insideId);
    try {
      const data = await (await apiRequest(endpoint + "/options?" + params)).json();
      if (attempt === view && dialog.open) placeForm(data, scene, key, status, attempt);
    } catch (error) {
      failure(status, error, attempt);
    }
  }

  function openRemoval(item) {
    const {status, attempt} = begin("Снять отметку");
    const hint = node("p", "atlas-building-hint");
    hint.append("«" + item.name + "» будет убрано с карты. Оно останется в списке сооружений деревни.");
    const remove = button("Убрать с карты", "atlas-button danger");
    remove.addEventListener("click", () => submit(() => apiRequest(endpoint + "/" + item.id + "/placement", {
      method: "PUT", body: JSON.stringify({
        layer: null, cell: null, expected: {layer: item.layer, cell: item.cell},
      }),
    }), remove, status, attempt, () => dialog.close()));
    message(status, "");
    body.replaceChildren(hint, status, remove);
  }

  async function openVisibility(item) {
    const {status, attempt} = begin("Видимость сооружения");
    const path = endpoint + "/" + item.id + "/visibility";
    try {
      const {villages, villageIds} = await (await apiRequest(path)).json();
      if (attempt !== view || !dialog.open) return;
      const hint = node("p", "atlas-building-hint",
        "Игроки выбранных деревень увидят «" + item.name + "» на карте. Эти разрешения дополняют обычные правила видимости.");
      const form = node("form", "atlas-building-form");
      const choices = node("fieldset", "atlas-building-choices");
      choices.append(node("legend", "", "Игроки деревень"));
      for (const village of villages) {
        const label = node("label");
        const checkbox = node("input");
        checkbox.type = "checkbox";
        checkbox.name = "village";
        checkbox.value = village.id;
        checkbox.checked = villageIds.includes(village.id);
        label.append(checkbox, node("span", "", village.name));
        choices.append(label);
      }
      const save = button("Сохранить доступ", "atlas-button primary");
      save.type = "submit";
      form.append(hint, choices, status, save);
      message(status, "");
      body.replaceChildren(form);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        submit(() => apiRequest(path, {method: "PUT",
          body: JSON.stringify({villageIds: new FormData(form).getAll("village")}),
        }), save, status, attempt, () => dialog.close());
      });
    } catch (error) {
      failure(status, error, attempt);
    }
  }

  function renderCell(scene, key, cell) {
    cellHost.replaceChildren();
    const item = available(scene).find((marker) => marker.cell === key);
    if (item) {
      const content = node("section", "atlas-cell-building");
      content.append(node("h3", "", "Сооружение"));
      const name = node("p", "atlas-cell-building-name");
      name.append(buildingIcon(item.typeCode), node("strong", "", item.name));
      content.append(name, node("p", "atlas-building-hint", item.typeName));
      if (adminMode && item.editable) {
        const close = button("Убрать с карты");
        close.addEventListener("click", () => openRemoval(item));
        const permissions = button("Настроить видимость");
        permissions.addEventListener("click", () => openVisibility(item));
        const actions = node("div", "atlas-building-actions");
        actions.append(permissions, close);
        content.append(actions);
      }
      cellHost.append(content);
    } else if (accepting(scene, cell)) {
      const place = button("Разместить сооружение", "atlas-button primary");
      place.addEventListener("click", () => openPlacement(scene, key));
      cellHost.append(place);
    } else if (adminMode && cell.surface === "land") {
      const current = scene.residence?.key === key;
      cellHost.append(node("p", "atlas-building-hint atlas-cell-building-note",
        current ? "Этот участок закреплён за резиденцией Каге." : "Размещение на этой клетке недоступно."));
    }
  }

  function villageByCode(code) {
    return visibleVillages.get(code);
  }

  return {load, sceneChanged, refreshFilters, filtered, renderCell, villageByCode};
}
