/** Coordinate atlas navigation, rendering, and interaction across world and village scenes. */
import {apiRequest, startTelegram} from "./telegram.js";
import {DEFAULT_CAMERA_PITCH, cellKey, groundDelta, mapBounds, mapCenter} from "./world-map-geometry.js";
import {createWorldMap2D} from "./world-map-2d.js";
import {buildingIcon, createBuildingsUI} from "./world-map-buildings.js";
import {renderCellBonuses} from "./world-map-rules.js";

const $ = (id) => document.getElementById(id);
const ui = {
  profileBack: $("profile-back"), worldBack: $("world-back"), title: $("atlas-title"),
  toolbar: $("atlas-toolbar"), layers: $("atlas-layers"), landscape: $("landscape"), countries: $("countries"),
  grid: $("map-grid"), terrain: $("map-terrain"), viewport: $("map-viewport"), canvas2d: $("map-2d"),
  canvas3d: $("map-3d"), markers: $("map-markers"), compass: $("map-compass"), furniture: $("map-furniture"),
  compassArrow: $("map-compass").querySelector("svg"), keys: $("map-keys"),
  camera: $("map-camera"), cameraOrbit: $("camera-orbit"), cameraPan: $("camera-pan"), cameraHint: $("camera-hint"),
  scale: $("map-scale"), scaleLabel: $("scale-label"), scaleBar: $("scale-bar"), fitMap: $("fit-map"), fitLabel: $("fit-label"),
  loading: $("map-loading"), loadingText: $("map-loading-text"), retry: $("map-retry"), message: $("map-message"),
  sidebar: $("atlas-sidebar"), directory: $("map-directory"), directoryTitle: $("directory-title"),
  directoryList: $("directory-list"), legend: $("country-legend"), countryList: $("country-list"),
  detail: $("map-detail"), detailTitle: $("detail-title"), detailClose: $("detail-close"),
  detailSummary: $("detail-summary"), detailFacts: $("detail-facts"), detailBonuses: $("detail-bonuses"), enterVillage: $("enter-village"),
  detailMessage: $("detail-message"),
};

const biomes = {
  coniferous: "Хвойный лес", desert: "Пустыня", farmland: "Поля и сады", forest: "Лес", jungle: "Джунгли",
  plains: "Равнина", rocky: "Каменистая местность", savanna: "Саванна", snow: "Снега", steppe: "Степь", swamp: "Болото", tundra: "Тундра",
};
const waters = {lake: "Озеро", sea: "Море", ocean: "Океан", pond: "Пруд"};
const relief = {lowland: "Низменность", hills: "Холмы", mountains: "Горы", plateau: "Плато", cliffs: "Скалы и каньоны", volcano: "Вулкан"};
const features = {
  spring: "Родник", waterfall: "Водопад", oasis: "Оазис", ruins: "Руины",
  settlement: "Город", base: "База", cave: "Пещера",
};
const villageStatuses = {active: "Действующая деревня", ruined: "Руины", inactive: "Неактивна"};
const neighborOffsets = [[1, 0], [1, -1], [0, -1], [-1, 0], [-1, 1], [0, 1]];
const MIN_CAMERA_PITCH = 21 * Math.PI / 180;
const MAX_CAMERA_PITCH = 86 * Math.PI / 180;
const number = new Intl.NumberFormat("ru", {maximumFractionDigits: 1});
const telegramHost = window.Telegram?.WebApp;
const query = new URLSearchParams(location.search);
const requestedVillage = /^[1-9]\d{0,18}$/.test(query.get("village") || "") ? query.get("village") : null;
const requestedWorldCell = query.get("world_cell");
const cameFromAdmin = query.get("from") === "admin";
const cameFromWorkspace = cameFromAdmin || query.get("from") === "player";
const pointers = new Map();
let dragging = false;
let preventMarkerClick = false;
let frameId = 0;
let world;
let scene;
let worldPending = false;
let villageRequest;
let terrainPending = null;
let noticeTimer;
const buildingManager = createBuildingsUI({
  filterHost: $("map-building-tools"),
  cellHost: $("map-cell-building"),
  dialog: $("map-building-dialog"),
  update() {
    if (!scene) return;
    buildingManager.refreshFilters(scene);
    updateDirectory();
    updateDetails();
    queueFrame();
  },
});

function element(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value) node.textContent = value;
  return node;
}

function landmark(ruined) {
  const pin = element("span", ruined ? "landmark ruined" : "landmark");
  pin.setAttribute("aria-hidden", "true");
  return pin;
}

function setPressed(button, active) {
  button.setAttribute("aria-pressed", String(active));
}

function identifyCell(cell) {
  return cellKey(cell.q, cell.r);
}

function createScene(data, insideId = null) {
  const cells = new Map(data.cells.map((cell) => [identifyCell(cell), cell]));
  const interior = Boolean(data.village);
  const headquarters = interior && data.cells.find((cell) => cell.building === "headquarters");
  return {
    data,
    cells,
    villages: new Map((data.villages || []).map((village) => [village.cell, village])),
    territories: new Map(data.territories.map((territory) => [territory.id, territory])),
    bounds: mapBounds(data.hex, data.cells),
    interior,
    insideId,
    residence: headquarters ? {
      key: identifyCell(headquarters), cell: identifyCell(headquarters), typeCode: "residence", name: "Резиденция Каге",
    } : null,
    view: {layer: "landscape", grid: interior, selectedKey: null},
    buildings: [],
    localMarkers: [],
    renderer2d: createWorldMap2D(ui.canvas2d, data),
    renderer3d: null,
    useTerrain: false,
    terrainUnavailable: false,
    cameraMode: "orbit",
    detailError: "",
  };
}

function mapSize() {
  return {width: ui.viewport.clientWidth, height: ui.viewport.clientHeight};
}

function fitScale(width, height) {
  const {minX, minY, maxX, maxY} = scene.bounds;
  const pad = Math.min(26, width * .05, height * .08);
  return Math.min((width - pad * 2) / (maxX - minX), (height - pad * 2) / (maxY - minY));
}

function fitMap() {
  if (!scene) return;
  const {width, height} = mapSize();
  if (!width || !height) return;
  const {minX, minY, maxX, maxY} = scene.bounds;
  Object.assign(scene.view, {
    centerX: (minX + maxX) / 2, centerY: (minY + maxY) / 2,
    scale: fitScale(width, height), yaw: 0, pitch: DEFAULT_CAMERA_PITCH,
  });
  queueFrame();
}

function mapScale(renderView) {
  const metersPerUnit = scene.data.hex.metersPerUnit;
  ui.scale.hidden = !(metersPerUnit > 0);
  if (ui.scale.hidden) return;
  const pixelsPerMeter = renderView.scale / metersPerUnit;
  const maximum = 100 / pixelsPerMeter;
  const unit = 10 ** Math.floor(Math.log10(maximum));
  const value = [5, 2, 1].find((step) => step * unit <= maximum) * unit;
  const text = value >= 1000 ? `${number.format(value / 1000)} км` : `${number.format(value)} м`;
  if (ui.scaleLabel.textContent !== text) ui.scaleLabel.textContent = text;
  ui.scaleBar.style.width = `${value * pixelsPerMeter}px`;
}

function updateControls() {
  const {interior, view, useTerrain, cameraMode} = scene;
  ui.layers.hidden = interior;
  setPressed(ui.landscape, view.layer === "landscape");
  setPressed(ui.countries, view.layer === "countries");
  setPressed(ui.grid, view.grid);
  ui.terrain.hidden = world.data.enable3d !== true || scene.terrainUnavailable;
  ui.terrain.disabled = Boolean(terrainPending);
  setPressed(ui.terrain, useTerrain);
  ui.terrain.setAttribute("aria-label", useTerrain ? "Рельеф в 3D. Вернуться к 2D" : "Рельеф в 3D");
  ui.camera.hidden = !useTerrain;
  setPressed(ui.cameraOrbit, cameraMode === "orbit");
  setPressed(ui.cameraPan, cameraMode === "pan");
  ui.cameraHint.textContent = cameraMode === "orbit" ? "В стороны — поворот. Вверх и вниз — наклон." :
    "Перетаскивай карту. Два пальца меняют масштаб.";
  ui.keys.textContent = (useTerrain && cameraMode === "orbit" ? "Стрелки вращают и наклоняют карту." :
    "Стрелки двигают карту.") + " Плюс и минус меняют масштаб, Enter выбирает клетку в центре.";
  ui.legend.hidden = interior || view.layer !== "countries";
}

function queueFrame() {
  if (!frameId) frameId = requestAnimationFrame(drawFrame);
}

function useCanvases(in3d) {
  ui.canvas2d.hidden = in3d;
  ui.canvas3d.hidden = !in3d;
}

/** Read the foreground controls once before projecting markers into the viewport. */
function markerObstacles() {
  const {left, top} = ui.viewport.getBoundingClientRect();
  return [ui.camera, ui.compass, ui.fitMap, ui.scale].flatMap((element) => {
    const rect = element.getBoundingClientRect();
    return rect.width && rect.height
      ? [{left: rect.left - left, top: rect.top - top, right: rect.right - left, bottom: rect.bottom - top}]
      : [];
  });
}

/** Project usable hit targets without cropping them or covering the map controls. */
function drawMarkers(renderer, {width, height, selectedKey}) {
  const obstacles = markerObstacles();
  const occupied = [];
  for (const {button, building, cell, key, shift = 0} of scene.localMarkers) {
    const modelPosition = building && renderer.projectBuilding?.(building);
    const position = modelPosition || renderer.project(cell);
    if (!position || !Number.isFinite(position.x) || !Number.isFinite(position.y)) {
      button.hidden = true;
      continue;
    }
    const x = position.x + (modelPosition ? 0 : shift);
    const {y} = position;
    const isBuilding = button.classList.contains("map-building-marker");
    const radius = isBuilding ? 16 : 22;
    const padding = radius + 4;
    const below = isBuilding ? padding : padding + 2;
    if (x < padding || x > width - padding || y < padding || y > height - below ||
        obstacles.some((box) => x + padding > box.left && x - padding < box.right &&
          y + below > box.top && y - padding < box.bottom)) {
      button.hidden = true;
      continue;
    }
    if (isBuilding && occupied.some((mark) => Math.abs(mark.x - x) < mark.radius + radius &&
        Math.abs(mark.y - y) < mark.radius + radius)) {
      button.hidden = true;
      continue;
    }
    occupied.push({x, y, radius});
    button.hidden = false;
    button.style.transform = `translate(${x}px, ${y}px) translate(-50%, -50%)`;
    if (!isBuilding) {
      button.style.setProperty("--marker-x", x + "px");
      button.style.setProperty("--marker-right", width - x + "px");
    }
    setPressed(button, key === selectedKey);
  }
}

function drawFrame() {
  frameId = 0;
  if (!scene) return;
  const {width, height} = mapSize();
  if (!width || !height) return;
  if (!scene.view.scale) fitMap();
  const renderView = {...scene.view, width, height, dpr: Math.min(3, window.devicePixelRatio || 1)};
  if (scene.useTerrain && scene.renderer3d) {
    try {
      useCanvases(true);
      scene.renderer3d.setBuildings(scene.buildings);
      scene.renderer3d.draw(renderView);
      if (scene.useTerrain) {
        mapScale(renderView);
        drawMarkers(scene.renderer3d, renderView);
        const northAngle = Math.atan2(Math.sin(renderView.yaw), Math.cos(renderView.yaw) * Math.sin(renderView.pitch));
        ui.compassArrow.style.transform = `rotate(${northAngle}rad)`;
        return;
      }
    } catch {
      disableTerrain(scene);
    }
  }
  useCanvases(false);
  ui.compassArrow.style.transform = "";
  scene.renderer2d.draw(renderView);
  mapScale(renderView);
  drawMarkers(scene.renderer2d, renderView);
}

function displayMessage(text) {
  clearTimeout(noticeTimer);
  ui.message.textContent = text;
  ui.message.hidden = !text;
  if (text) noticeTimer = setTimeout(() => { ui.message.hidden = true; }, 5500);
}

function disableTerrain(owner) {
  if (owner.terrainUnavailable) return;
  owner.terrainUnavailable = true;
  owner.useTerrain = false;
  try {
    owner.renderer3d?.dispose();
  } catch {
    // The WebGL resources may already be unavailable after context loss.
  } finally {
    owner.renderer3d = null;
    if (scene === owner) {
      updateControls();
      displayMessage("Рельеф в 3D недоступен. Карта открыта в 2D.");
      queueFrame();
    }
  }
}

async function toggleTerrain() {
  const owner = scene;
  if (world.data.enable3d !== true || terrainPending || owner.terrainUnavailable) return;
  if (owner.renderer3d) {
    owner.useTerrain = !owner.useTerrain;
    updateControls();
    queueFrame();
    return;
  }
  const pending = {};
  terrainPending = pending;
  updateControls();
  try {
    const {createWorldMap3D} = await import("./world-map-3d.js");
    if (terrainPending !== pending || scene !== owner) return;
    owner.renderer3d = createWorldMap3D(ui.canvas3d, owner.data, () => disableTerrain(owner), owner.renderer2d.getSurface);
    owner.useTerrain = true;
  } catch {
    if (terrainPending === pending) disableTerrain(owner);
  } finally {
    if (terrainPending === pending) {
      terrainPending = null;
      updateControls();
      queueFrame();
    }
  }
}

function makeDirectoryEntry(key, title, ruined, own = false, buildingType = null) {
  const item = element("li");
  const button = element("button", "directory-item");
  button.type = "button";
  button.dataset.own = String(own);
  button.append(buildingType ? buildingIcon(buildingType) : landmark(ruined), element("span", "directory-name", title));
  if (own) button.append(element("span", "directory-own", "Твоя"));
  button.addEventListener("click", () => {
    revealCell(key);
    selectCell(key);
    ui.detailTitle.focus({preventScroll: true});
  });
  item.append(button);
  return item;
}

function addBuildingMarkers() {
  for (const building of scene.buildings) {
    const key = building.cell;
    const cell = scene.cells.get(key);
    if (!cell) continue;
    const colocated = scene.villages.has(key);
    ui.directoryList.append(makeDirectoryEntry(key, building.name, false, false, building.typeCode));
    const button = element("button", "map-marker map-building-marker");
    button.type = "button";
    button.hidden = true;
    button.dataset.buildingType = building.typeCode;
    button.dataset.mapBuilding = building.id ?? "residence";
    button.title = building.name;
    button.setAttribute("aria-label", building.name);
    const pin = element("span", "map-building-pin");
    pin.append(buildingIcon(building.typeCode));
    button.append(pin);
    button.addEventListener("click", () => selectCell(key));
    scene.localMarkers.push({button, building, key, cell, shift: colocated ? 39 : 0});
    ui.markers.append(button);
  }
}

function updateDirectory() {
  const {data, villages, interior} = scene;
  ui.directoryList.replaceChildren();
  ui.countryList.replaceChildren();
  ui.markers.replaceChildren();
  scene.localMarkers = [];
  scene.buildings = buildingManager.filtered(scene);
  if (interior) {
    ui.directoryTitle.textContent = "Сооружения";
    addBuildingMarkers();
    if (!ui.directoryList.childElementCount) ui.directoryList.append(element("li", "directory-hint", "На плане нет сооружений."));
    return;
  }

  ui.directoryTitle.textContent = "Деревни и отметки";
  for (const [key, village] of villages) {
    const own = village.id === data.myVillageId;
    const ruined = village.status === "ruined";
    const cell = scene.cells.get(key);
    if (!cell) continue;
    ui.directoryList.append(makeDirectoryEntry(key, village.name, ruined, own));
    const button = element("button", "map-marker");
    button.type = "button";
    button.hidden = true;
    button.dataset.own = String(own);
    button.setAttribute("aria-label", village.name);
    button.title = village.name;
    button.append(landmark(ruined), element("span", "map-marker-label", village.name));
    button.addEventListener("click", () => selectCell(key));
    scene.localMarkers.push({button, key, cell});
    ui.markers.append(button);
  }
  addBuildingMarkers();

  const used = new Set(data.cells.filter((cell) => cell.surface === "land").map((cell) => cell.territoryId));
  for (const territory of data.territories) {
    if (!used.has(territory.id)) continue;
    const item = element("li");
    const swatch = element("span", "country-swatch");
    swatch.setAttribute("aria-hidden", "true");
    swatch.style.setProperty("--swatch", territory.color);
    item.append(swatch, element("span", "", territory.name));
    ui.countryList.append(item);
  }
  if (used.has(null)) {
    const item = element("li");
    const swatch = element("span", "country-swatch");
    swatch.setAttribute("aria-hidden", "true");
    swatch.style.setProperty("--swatch", "#a2a08c");
    item.append(swatch, element("span", "", "Без принадлежности"));
    ui.countryList.append(item);
  }
}

function fact(label, value) {
  const row = element("div");
  row.append(element("dt", "", label), element("dd", "", value));
  return row;
}

function updateDetails() {
  const key = scene.view.selectedKey;
  const cell = scene.cells.get(key);
  ui.directory.hidden = Boolean(cell);
  ui.detail.hidden = !cell;
  if (!cell) return;
  const village = scene.villages.get(key);
  const residence = scene.residence?.key === key;
  const isWater = cell.surface === "water";
  const terrain = isWater ? waters[cell.water] || "Вода" : biomes[cell.biome] || "Суша";
  const territory = scene.territories.get(village?.territoryId || cell.territoryId);
  const isOwn = village && village.id === scene.data.myVillageId;
  ui.detailTitle.textContent = village?.name || (residence ? scene.residence.name : "") || cell.name || features[cell.feature] || terrain;
  ui.detailSummary.textContent = isOwn ? "Твоя деревня" : "";
  ui.detailSummary.hidden = !isOwn;
  const facts = [];
  if (village) facts.push(fact("Статус", villageStatuses[village.status]));
  if (!scene.interior) facts.push(fact("Принадлежность", territory?.name || (isWater ? "Открытая вода" : "Без принадлежности")));
  facts.push(fact(isWater ? "Водоём" : "Биом", terrain));
  if (!isWater && relief[cell.relief]) facts.push(fact("Рельеф", relief[cell.relief]));
  if (isWater && cell.depth > 0) facts.push(fact("Глубина", `${number.format(cell.depth)} м`));
  if (!isWater && cell.elevation !== 0) facts.push(fact("Высота", `${number.format(cell.elevation)} м`));
  if (features[cell.feature]) facts.push(fact("Особенность", features[cell.feature]));
  if (cell.rivers?.some((edge) => edge > 0)) facts.push(fact("Вода на клетке", "Река"));
  ui.detailFacts.replaceChildren(...facts);
  const neighbors = neighborOffsets.map(([q, r]) => scene.cells.get(cellKey(cell.q + q, cell.r + r))).filter(Boolean);
  const bonuses = renderCellBonuses(cell, neighbors);
  ui.detailBonuses.replaceChildren(...(bonuses ? [bonuses] : []));
  buildingManager.renderCell(scene, key, cell);
  ui.enterVillage.hidden = !(isOwn || (village && buildingManager.villageByCode(village.id)));
  ui.enterVillage.disabled = Boolean(villageRequest);
  ui.enterVillage.textContent = villageRequest ? "Загружаем план…" : "Войти в деревню";
  ui.detailMessage.textContent = scene.detailError;
  ui.detailMessage.hidden = !scene.detailError;
}

function setMapGestures(active) {
  if (!telegramHost?.isVersionAtLeast?.("7.7")) return;
  if (active) telegramHost.disableVerticalSwipes?.();
  else telegramHost.enableVerticalSwipes?.();
}

function activateScene(next, focus = false) {
  const keepTerrain = scene?.useTerrain || Boolean(terrainPending);
  if (scene && scene !== next) {
    // Both layers use one canvas and one WebGL context. Release the old scene
    // before handing the context to a renderer for the new layer.
    scene.renderer3d?.dispose();
    scene.renderer3d = null;
    scene.useTerrain = false;
    terrainPending = null;
  }
  scene = next;
  pointers.clear();
  setDragging(false);
  displayMessage("");
  const title = next.data.village?.name || "Карта мира";
  ui.title.textContent = title;
  ui.fitLabel.textContent = next.interior ? "Весь план" : "Вся карта";
  document.title = `${title} · Shinobi Way`;
  ui.worldBack.hidden = !next.interior;
  ui.profileBack.hidden = next.interior || !cameFromWorkspace;
  ui.toolbar.hidden = ui.viewport.hidden = ui.sidebar.hidden = ui.compass.hidden = ui.furniture.hidden = false;
  ui.loading.hidden = true;
  buildingManager.sceneChanged(next);
  updateDirectory();
  updateControls();
  updateDetails();
  if (!scene.view.scale) fitMap();
  queueFrame();
  if (keepTerrain && !scene.useTerrain) void toggleTerrain();
  if (focus) ui.viewport.focus({preventScroll: true});
}

function selectCell(key) {
  if (!scene || scene.view.selectedKey === key) return;
  if (villageRequest) {
    villageRequest.abort();
    villageRequest = null;
  }
  scene.view.selectedKey = key;
  scene.detailError = "";
  updateDetails();
  queueFrame();
}

function projection() {
  return scene.useTerrain ? scene.renderer3d : scene.renderer2d;
}

function revealCell(key) {
  const cell = scene.cells.get(key);
  const {width, height} = mapSize();
  let position;
  try {
    position = projection().project(cell);
  } catch {
    if (scene.useTerrain) disableTerrain(scene);
  }
  const margin = 40;
  if (position && position.x > margin && position.x < width - margin && position.y > margin && position.y < height - margin) return;
  const {x, y} = mapCenter(scene.data.hex, cell.q, cell.r);
  scene.view.centerX = x;
  scene.view.centerY = y;
  queueFrame();
}

function pickCell(x, y) {
  try {
    selectCell(projection().pick(x, y));
  } catch (failure) {
    if (!scene.useTerrain) throw failure;
    disableTerrain(scene);
  }
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(value, max));
}

function constrainCenter() {
  const {width, height} = mapSize();
  const {minX, minY, maxX, maxY} = scene.bounds;
  const view = scene.view;
  const horizontalPad = width * .27 / view.scale;
  const verticalPad = height * .27 / view.scale;
  view.centerX = clamp(view.centerX, minX - horizontalPad, maxX + horizontalPad);
  view.centerY = clamp(view.centerY, minY - verticalPad, maxY + verticalPad);
}

function groundMotion(dx, dy, scale = scene.view.scale) {
  const {yaw, pitch} = scene.view;
  return scene.useTerrain ? groundDelta(dx, dy, scale, yaw, pitch) : groundDelta(dx, dy, scale);
}

function zoomAt(factor, x, y, previousX = x, previousY = y) {
  const {width, height} = mapSize();
  const view = scene.view;
  const fit = fitScale(width, height);
  const scale = clamp(view.scale * factor, fit * .76, fit * 14);
  const previous = groundMotion(previousX - width / 2, previousY - height / 2);
  const next = groundMotion(x - width / 2, y - height / 2, scale);
  view.centerX += previous.x - next.x;
  view.centerY += previous.y - next.y;
  view.scale = scale;
  constrainCenter();
  queueFrame();
}

function pan(dx, dy) {
  const offset = groundMotion(dx, dy);
  scene.view.centerX -= offset.x;
  scene.view.centerY -= offset.y;
  constrainCenter();
  queueFrame();
}

function moveCamera(dx, dy, orbit) {
  if (orbit && scene.useTerrain) {
    const view = scene.view;
    view.yaw = (view.yaw - dx * .01) % (2 * Math.PI);
    view.pitch = clamp(view.pitch + dy * .009, MIN_CAMERA_PITCH, MAX_CAMERA_PITCH);
    queueFrame();
  } else pan(dx, dy);
}

function mapPoint(event) {
  const rect = ui.viewport.getBoundingClientRect();
  return {x: event.clientX - rect.left, y: event.clientY - rect.top};
}

function setDragging(active) {
  dragging = active;
  if (active) preventMarkerClick = true;
  ui.viewport.dataset.dragging = String(active);
}

function capturePointer(id) {
  if (!ui.viewport.hasPointerCapture(id)) ui.viewport.setPointerCapture(id);
}

ui.viewport.addEventListener("pointerdown", (event) => {
  const primary = event.button === 0;
  if (!scene?.view.scale || (!primary && !(scene.useTerrain && event.button === 2))) return;
  if (!pointers.size) {
    setDragging(false);
    preventMarkerClick = false;
  }
  const onMarker = Boolean(event.target.closest(".map-marker"));
  const point = mapPoint(event);
  const orbit = scene.useTerrain && scene.cameraMode === "orbit" && primary && !event.shiftKey;
  pointers.set(event.pointerId, {...point, start: point, onMarker, primary, orbit});
  if (pointers.size > 1) {
    setDragging(true);
    for (const [id, pointer] of pointers) {
      pointer.orbit = false;
      capturePointer(id);
    }
  } else if (!onMarker) capturePointer(event.pointerId);
});

ui.viewport.addEventListener("pointermove", (event) => {
  const previous = pointers.get(event.pointerId);
  if (!previous || pointers.size > 2) return;
  const point = mapPoint(event);
  if (pointers.size === 2) {
    const other = Array.from(pointers).find(([id]) => id !== event.pointerId)[1];
    const before = Math.hypot(previous.x - other.x, previous.y - other.y);
    const after = Math.hypot(point.x - other.x, point.y - other.y);
    zoomAt(Math.max(1, after) / Math.max(1, before), (point.x + other.x) / 2, (point.y + other.y) / 2,
      (previous.x + other.x) / 2, (previous.y + other.y) / 2);
  } else if (dragging) moveCamera(point.x - previous.x, point.y - previous.y, previous.orbit);
  else if (Math.hypot(point.x - previous.start.x, point.y - previous.start.y) >= 5) {
    setDragging(true);
    capturePointer(event.pointerId);
    moveCamera(point.x - previous.start.x, point.y - previous.start.y, previous.orbit);
  }
  pointers.set(event.pointerId, {...previous, ...point});
});

function finishPointer(event) {
  if (event.type === "lostpointercapture" && event.target !== ui.viewport) return;
  const pointer = pointers.get(event.pointerId);
  if (!pointer) return;
  pointers.delete(event.pointerId);
  if (pointers.size) return;
  if (!dragging && pointer.primary && !pointer.onMarker && event.type === "pointerup") {
    const point = mapPoint(event);
    pickCell(point.x, point.y);
  }
  setDragging(false);
}

for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) ui.viewport.addEventListener(type, finishPointer);
ui.viewport.addEventListener("contextmenu", (event) => { if (scene?.useTerrain) event.preventDefault(); });
ui.viewport.addEventListener("click", (event) => {
  if (preventMarkerClick && event.detail && event.target.closest(".map-marker")) event.stopPropagation();
}, {capture: true});
ui.viewport.addEventListener("wheel", (event) => {
  if (!scene?.view.scale) return;
  event.preventDefault();
  const point = mapPoint(event);
  const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 220 : 1);
  zoomAt(Math.exp(-clamp(delta, -300, 300) * .002), point.x, point.y);
}, {passive: false});

const keyMoves = {ArrowLeft: [52, 0], ArrowRight: [-52, 0], ArrowUp: [0, 52], ArrowDown: [0, -52]};
ui.viewport.addEventListener("keydown", (event) => {
  if (!scene?.view.scale || event.target !== ui.viewport) return;
  const {width, height} = mapSize();
  if (keyMoves[event.key]) moveCamera(...keyMoves[event.key], scene.cameraMode === "orbit" && !event.shiftKey);
  else if (event.key === "+" || event.key === "=") zoomAt(1.32, width / 2, height / 2);
  else if (event.key === "-") zoomAt(1 / 1.32, width / 2, height / 2);
  else if (event.key === "Enter") pickCell(width / 2, height / 2);
  else if (event.key === "Home") fitMap();
  else if (event.key === "Escape") selectCell(null);
  else return;
  event.preventDefault();
});

async function openVillage() {
  if (scene !== world || villageRequest) return;
  const village = scene.villages.get(scene.view.selectedKey);
  if (!village) return;
  const known = buildingManager.villageByCode(village.id);
  if (!known && village.id !== world.data.myVillageId) return;
  const request = new AbortController();
  villageRequest = request;
  scene.detailError = "";
  updateDetails();
  try {
    const response = await apiRequest(known ? "/app/map/villages/" + known.id : "/app/map/my-village", {signal: request.signal});
    const data = await response.json();
    if (request.signal.aborted || scene !== world) return;
    if (data.village?.id !== village.id || data.revision !== world.data.revision) {
      world.detailError = "Карта или твоя деревня изменились. Открой карту мира из бота снова.";
      return;
    }
    const next = createScene(data, known?.id ?? data.village?.recordId);
    if (!history.state?.shinobiMapVillage) history.pushState({...history.state, shinobiMapVillage: village.id}, "");
    activateScene(next, true);
  } catch (failure) {
    if (request.signal.aborted) return;
    world.detailError = failure.status ? failure.message : "Не удалось загрузить план деревни. Попробуй ещё раз.";
  } finally {
    if (villageRequest === request) {
      villageRequest = null;
      updateDetails();
    }
  }
}

function backToWorld() {
  if (!scene?.interior) return;
  if (history.state?.shinobiMapVillage) history.back();
  else activateScene(world, true);
}

function restoreVillageFromHistory() {
  const id = typeof history.state?.shinobiMapVillage === "string" ? history.state.shinobiMapVillage : world.data.myVillageId;
  const village = world.data.villages.find((entry) => entry.id === id);
  if (village) {
    selectCell(village.cell);
    void openVillage();
  }
}

async function openLinkedVillage() {
  try {
    const response = await apiRequest("/app/map/villages/" + requestedVillage);
    const data = await response.json();
    if (scene !== world) return;
    const next = createScene(data, requestedVillage);
    activateScene(next);
    const cell = query.get("cell");
    if (next.cells.has(cell)) {
      revealCell(cell);
      selectCell(cell);
    }
  } catch (failure) {
    if (scene === world) displayMessage(failure.message || "Не удалось открыть план деревни.");
  }
}

window.addEventListener("popstate", () => {
  if (!world) return;
  if (scene.interior && !history.state?.shinobiMapVillage) activateScene(world, true);
  else if (!scene.interior && history.state?.shinobiMapVillage) restoreVillageFromHistory();
});

async function loadWorld() {
  if (worldPending) return;
  worldPending = true;
  ui.loadingText.textContent = "Загружаем карту…";
  ui.retry.hidden = true;
  try {
    const path = "/app/map/world";
    const personal = startTelegram() ? await apiRequest(path).catch(() => null) : null;
    const response = personal ?? await fetch(path, {cache: "no-store"});
    if (!response.ok) throw Object.assign(new Error("Карта мира пока недоступна."), {status: response.status});
    world = createScene(await response.json());
    setMapGestures(true);
    activateScene(world);
    if (world.cells.has(requestedWorldCell)) {
      revealCell(requestedWorldCell);
      selectCell(requestedWorldCell);
    }
    if (personal) {
      try {
        await buildingManager.load();
        buildingManager.refreshFilters(scene);
        updateDirectory();
        updateDetails();
        queueFrame();
      } catch (failure) {
        if (![401, 403, 404].includes(failure.status)) displayMessage("Не удалось загрузить здания на карте.");
      }
    }
    if (personal && requestedVillage) await openLinkedVillage();
    else if (history.state?.shinobiMapVillage) restoreVillageFromHistory();
  } catch (failure) {
    ui.loadingText.textContent = failure.status ? failure.message : "Не удалось загрузить карту. Проверь соединение и попробуй ещё раз.";
    ui.retry.hidden = false;
  } finally {
    worldPending = false;
  }
}

function setLayer(layer) {
  scene.view.layer = layer;
  updateControls();
  queueFrame();
}

ui.landscape.addEventListener("click", () => setLayer("landscape"));
ui.countries.addEventListener("click", () => setLayer("countries"));
ui.grid.addEventListener("click", () => {
  scene.view.grid = !scene.view.grid;
  updateControls();
  queueFrame();
});
ui.terrain.addEventListener("click", toggleTerrain);
ui.cameraOrbit.addEventListener("click", () => {
  scene.cameraMode = "orbit";
  updateControls();
});
ui.cameraPan.addEventListener("click", () => {
  scene.cameraMode = "pan";
  updateControls();
});
ui.fitMap.addEventListener("click", fitMap);
ui.detailClose.addEventListener("click", () => {
  selectCell(null);
  ui.viewport.focus({preventScroll: true});
});
ui.enterVillage.addEventListener("click", openVillage);
ui.worldBack.addEventListener("click", backToWorld);
if (cameFromAdmin) {
  ui.profileBack.href = "/app/admin#villages" + (requestedVillage ? "/" + requestedVillage : "");
  ui.profileBack.title = "Открыть управление деревней";
  ui.profileBack.setAttribute("aria-label", ui.profileBack.title);
}
ui.profileBack.hidden = !cameFromWorkspace;
ui.retry.addEventListener("click", loadWorld);
new ResizeObserver(queueFrame).observe(ui.viewport);
window.addEventListener("resize", queueFrame);
window.addEventListener("pagehide", () => { if (world) setMapGestures(false); });
window.addEventListener("pageshow", (event) => { if (event.persisted && world) setMapGestures(true); });
void loadWorld();
