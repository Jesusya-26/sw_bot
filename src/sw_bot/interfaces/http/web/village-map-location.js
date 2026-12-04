import {button, node} from "./player-ui.js";
import {apiRequest} from "./telegram.js";
import {cellKey, hexCorners, landColor, mapBounds, mapCenter, waterColor} from "./world-map-geometry.js";

// Legacy building positions use one-based coordinates on the original radius-four plan.
const origin = 5;
const namespace = "http://www.w3.org/2000/svg";
const gridRadius = 2;
const label = (cell) => cell.name || "Участок " + cellKey(cell.q, cell.r).replace(",", " · ");

function schematic() {
  const cells = [];
  for (let r = -gridRadius; r <= gridRadius; r += 1) {
    for (let q = -gridRadius; q <= gridRadius; q += 1) {
      if (Math.abs(q + r) <= gridRadius) {
        cells.push({q, r, surface: "land", building: q === 0 && r === 0 ? "headquarters" : "none"});
      }
    }
  }
  return {cells, hex: {radius: 22, origin: {x: 0, y: 0}}, schematic: true};
}

async function loadPlan(villageId) {
  try {
    return await (await apiRequest("/app/map/villages/" + villageId)).json();
  } catch (failure) {
    if (failure.status === 404) return schematic();
    throw failure;
  }
}

async function loadCountry({villageId, territoryId}) {
  const world = await (await apiRequest("/app/map/world")).json();
  const editable = territoryId == null && villageId
    ? (await (await apiRequest("/app/map/buildings")).json()).editableVillages.find((village) => village.id === villageId)
    : null;
  const id = territoryId ?? editable?.territoryId;
  if (!id) throw new Error("Для этой деревни пока нет страны на карте.");
  const territory = world.territories.find((entry) => entry.id === id);
  const cells = world.cells.filter((cell) => cell.territoryId === id);
  if (!cells.length) throw new Error("В этой стране пока нет доступных участков.");
  return {hex: world.hex, cells, title: territory?.name || "Страна", layer: "world"};
}

export function villageMapUrl(villageId, from = "admin", cell = null) {
  const query = new URLSearchParams({village: villageId, from});
  if (cell) query.set("cell", cellKey(cell.q, cell.r));
  return "/app/map?" + query;
}

function svg(tag, attributes = {}) {
  const element = document.createElementNS(namespace, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

export function legacyVillagePlacement(x, y) {
  return x != null && y != null
    ? {layer: "village", cell: cellKey(Number(x) - origin, Number(y) - origin)} : null;
}

function isSelectable(plan, cell) {
  return plan.layer === "world" || (cell.surface === "land" && cell.building !== "headquarters");
}

function locationMap(plan, initial, choose) {
  const {minX, minY, maxX, maxY} = mapBounds(plan.hex, plan.cells);
  const pad = 8;
  const map = svg("svg", {
    viewBox: [minX - pad, minY - pad, maxX - minX + pad * 2, maxY - minY + pad * 2].join(" "),
    role: choose ? "group" : "img",
    "aria-label": choose ? "Выбор участка на плане деревни" : "Расположение сооружения на плане деревни",
    class: "village-location-map",
  });
  const shapes = new Map();
  let selected = null;
  const marker = svg("g", {class: "village-location-pin", "aria-hidden": "true"});
  marker.append(svg("circle", {r: 12}), svg("circle", {r: 4}));

  function highlight(cell) {
    if (selected) shapes.get(cellKey(selected.q, selected.r))?.removeAttribute("data-selected");
    selected = cell;
    if (!cell) {
      marker.remove();
      return;
    }
    const position = mapCenter(plan.hex, cell.q, cell.r);
    shapes.get(cellKey(cell.q, cell.r))?.setAttribute("data-selected", "true");
    marker.setAttribute("transform", "translate(" + position.x + " " + position.y + ")");
    map.append(marker);
  }

  for (const cell of plan.cells) {
    const key = cellKey(cell.q, cell.r);
    const points = hexCorners(plan.hex, cell.q, cell.r).map(({x, y}) => x + "," + y).join(" ");
    const fill = plan.schematic ? "#383942" : cell.surface === "land" ? landColor(cell) : waterColor(cell);
    const shape = svg("polygon", {points, fill});
    const title = svg("title");
    title.textContent = cell.building === "headquarters" ? "Резиденция Каге" : label(cell);
    shape.append(title);
    if (choose && isSelectable(plan, cell)) {
      shape.dataset.locationCell = key;
      shape.addEventListener("click", () => { highlight(cell); choose(cell); });
    }
    if (!choose) shape.setAttribute("aria-hidden", "true");
    shapes.set(key, shape);
    map.append(shape);
    if (cell.building && cell.building !== "none") {
      const {x, y} = mapCenter(plan.hex, cell.q, cell.r);
      map.append(svg("circle", {cx: x, cy: y, r: 4, class: "village-location-landmark", "aria-hidden": "true"}));
    }
  }
  highlight(initial);
  return {map, highlight};
}

export async function renderLocation(section, {villageId, placement, from}) {
  const message = node("p", "Загружаем план…", "village-location-note");
  message.setAttribute("role", "status");
  section.append(message);
  try {
    const country = placement.layer === "world";
    const plan = country ? await loadCountry({territoryId: placement.territoryId, villageId}) : await loadPlan(villageId);
    if (!section.isConnected) return;
    const cell = plan.cells.find((entry) => cellKey(entry.q, entry.r) === placement.cell);
    if (!cell) {
      message.textContent = "Старая отметка за пределами текущего плана.";
      return;
    }
    const {map} = locationMap(plan, cell);
    if (plan.schematic) message.textContent = "Схема участков";
    else {
      message.remove();
      const link = node("a", country ? "На карте страны" : "На карте деревни", "village-location-link");
      link.href = country
        ? "/app/map?" + new URLSearchParams({from, world_cell: placement.cell})
        : villageMapUrl(villageId, from, cell);
      section.append(link);
    }
    section.append(map);
  } catch (failure) {
    if (section.isConnected) message.textContent = failure.message;
  }
}

export function locationField(villageId, initial) {
  const area = node("section", "", "vmanage-location vmanage-field-full");
  area.append(node("h3", "Расположение"));
  const status = node("p", "", "village-location-note");
  status.setAttribute("role", "status");
  const actions = node("div", "", "vmanage-actions");
  const open = button("Разместить на карте", "admin-control");
  const clear = button("Снять отметку", "admin-control");
  const dialog = node("dialog", "", "village-location-dialog");
  dialog.setAttribute("aria-label", "Выбор участка");
  const title = node("h3", "Размещение сооружения");
  const scope = node("select");
  scope.append(new Option("Деревня", "village"), new Option("Страна", "world"));
  const scopeField = node("label", "", "vmanage-field");
  scopeField.append(node("span", "Область карты"), scope);
  const body = node("div", "", "village-location-body");
  const chooser = node("select");
  const accessible = node("label", "", "vmanage-field");
  accessible.append(node("span", "Участок"), chooser);
  accessible.hidden = true;
  const footer = node("div", "", "vmanage-actions");
  const save = button("Подтвердить точку", "admin-primary");
  const cancel = button("Отмена", "admin-control");
  save.disabled = true;
  footer.append(save, cancel);
  dialog.append(title, scopeField, body, accessible, footer);
  actions.append(open, clear);
  area.append(status, actions, dialog);
  let placement = initial;
  const plans = new Map();
  let selected;
  let generation = 0;

  function update() {
    const hasLocation = Boolean(placement);
    open.textContent = hasLocation ? "Изменить точку" : "Разместить на карте";
    clear.hidden = !hasLocation;
    status.textContent = hasLocation ? describePlacement(placement) : "Точка ещё не выбрана.";
  }

  cancel.addEventListener("click", () => dialog.close());
  clear.addEventListener("click", () => {
    placement = null;
    update();
    open.focus();
  });
  save.addEventListener("click", () => {
    if (!selected) return;
    placement = {layer: scope.value, cell: cellKey(selected.q, selected.r)};
    update();
    dialog.close();
  });
  async function load() {
    const version = ++generation;
    const layer = scope.value;
    selected = null;
    save.disabled = accessible.hidden = true;
    const message = node("p", "Загружаем план…", "village-location-note");
    message.setAttribute("role", "status");
    body.replaceChildren(message);
    try {
      if (!plans.has(layer)) {
        plans.set(layer, layer === "world" ? await loadCountry({villageId}) : await loadPlan(villageId));
      }
      const plan = plans.get(layer);
      if (version !== generation || !dialog.open || !area.isConnected) return;
      const validCells = plan.cells.filter((cell) => isSelectable(plan, cell));
      selected = placement?.layer === layer
        ? validCells.find((cell) => cellKey(cell.q, cell.r) === placement.cell) ?? null : null;
      const legend = node("p", plan.schematic ? "Схема участков. Выберите клетку."
        : layer === "world" ? plan.title + " · Выберите клетку"
          : "Выберите клетку на плане деревни.", "village-location-note");
      const {map, highlight} = locationMap(plan, selected, (cell) => {
        selected = cell;
        chooser.value = cellKey(cell.q, cell.r);
        save.disabled = false;
      });
      chooser.replaceChildren(new Option("Выбрать участок", ""), ...validCells.map((cell) => new Option(label(cell), cellKey(cell.q, cell.r))));
      chooser.value = selected ? cellKey(selected.q, selected.r) : "";
      chooser.onchange = () => {
        selected = validCells.find((cell) => cellKey(cell.q, cell.r) === chooser.value) ?? null;
        highlight(selected);
        save.disabled = !selected;
      };
      save.disabled = !selected;
      accessible.hidden = false;
      body.replaceChildren(legend, map);
    } catch (failure) {
      if (version === generation && dialog.open) message.textContent = failure.message;
    }
  }
  scope.addEventListener("change", load);
  open.addEventListener("click", () => {
    scope.value = placement?.layer ?? "village";
    dialog.showModal();
    load();
  });
  update();
  return {
    area,
    change: () => placement?.layer === initial?.layer && placement?.cell === initial?.cell ? undefined : placement,
  };
}

export function describePlacement(placement) {
  if (!placement) return "Без отметки";
  return (placement.layer === "world" ? "Страна" : "Деревня") + " · участок " + placement.cell.replace(",", " / ");
}
