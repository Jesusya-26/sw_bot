/** Load the player workspace and keep navigation, access state, and draft lifetimes in sync. */
import {apiRequest, readJson, startTelegram} from "./telegram.js";
import {guardDraftNavigation} from "./draft-navigation.js";
import {dateLabel, empty, node, playerApi, routeLink} from "./player-ui.js";
import {hasFormDrafts, mountPost, mountProfile} from "./player-forms.js";
import {hasSectionDrafts} from "./player-section-editor.js";
import {mountAccount} from "./player-account.js";
import {mountCatalog} from "./player-catalog.js";
import {mountVillage} from "./village-browser.js";
import {mountGallery} from "./player-gallery.js";
import {mountRequests} from "./player-requests.js";
import {mountDossier} from "./player-dossier-view.js";
import {mountPuppets} from "./player-puppets.js";
import {hasRawDossierDrafts} from "./player-dossier-work.js";
import {mountPlayerModel} from "./character-model-view.js";

const nav = document.querySelector("#player-nav");
const atlasLink = document.querySelector("#player-nav-map");
const heading = document.querySelector("#player-heading");
const content = document.querySelector("#player-content");
const access = document.querySelector("#player-access");
const status = document.querySelector("#player-status");
const actions = document.querySelector("#player-actions");
const errorPanel = document.querySelector("#player-error");
const errorMessage = document.querySelector("#player-error-message");
const retryButton = document.querySelector("#player-retry");
const routes = {
  account: {title: "Профиль игрока", mount: mountAccount},
  dossier: {title: "Моё досье", mount: mountDossier},
  puppets: {title: "Марионетки", mount: mountPuppets, nav: "dossier"},
  profile: {title: "Моё досье", mount: mountDossier, nav: "dossier"},
  village: {title: "Моя деревня", mount: mountVillage},
  catalog: {title: "Справочники", mount: mountCatalog},
  requests: {title: "Мои заявки", mount: mountRequests},
  "new-request": {title: "Подать заявку", mount: mountNewRequest, nav: "requests"},
  gallery: {title: "Галерея", mount: mountGallery},
  model: {title: "3D-модель", mount: mountPlayerModel, nav: "gallery"},
  post: {title: "Отправить посты", mount: mountPost, nav: "requests"},
};

let sessionReady = false;
let current = null;
let retryAction = null;

function readRoute() {
  const [section, detail, mode, building] = location.hash.slice(1).split("/");
  const launchView = new URLSearchParams(location.search).get("view");
  const name = Object.hasOwn(routes, section) ? section : launchView === "model" ? "model" : "account";
  const id = name === "requests" && /^[1-9]\d{0,18}$/.test(detail || "") ? detail : null;
  const dossierSection = ["overview", "stats", "equipment", "combat", "social", "features", "statistics", "genomes"].includes(detail)
    ? detail : null;
  const dossierMode = name === "dossier" && ["raw", "review"].includes(detail) ? detail : null;
  const villageSection = name === "village" ? detail : null;
  const villageView = villageSection && ["admin", "player"].includes(mode) ? mode : null;
  const villageBuilding = villageSection === "buildings" && /^[1-9]\d{0,18}$/.test(building || "") ? building : null;
  return {name, id, dossierMode, villageSection, villageView, villageBuilding,
    section: name === "profile" ? "overview" : name === "dossier" ? dossierSection : null};
}

function navigate(route) {
  if (location.hash !== "#" + route) history.pushState(null, "", "#" + route);
  render(true);
}

function reportError(message = "", action = null) {
  errorMessage.textContent = message;
  errorPanel.hidden = !message;
  retryButton.hidden = !action;
  retryAction = action;
}

function clearScreen() {
  if (current) {
    current.controller.abort();
    for (const cleanup of current.cleanups) cleanup();
    for (const url of current.images) URL.revokeObjectURL(url);
  }
  current = null;
  content.replaceChildren();
  actions.replaceChildren();
}

function closeAccess(failure) {
  sessionReady = false;
  clearScreen();
  nav.hidden = true;
  access.hidden = true;
  heading.textContent = "Личный кабинет";
  status.hidden = true;
  reportError(failure.message, enter);
}

function screenContext(screen, route) {
  const active = () => current === screen && !screen.controller.signal.aborted;
  const request = (path, options) => {
    const signals = [screen.controller.signal, options?.signal].filter(Boolean);
    const signal = signals.length > 1 && typeof AbortSignal.any === "function"
      ? AbortSignal.any(signals) : signals.at(-1);
    return apiRequest(playerApi + path, {...options, signal});
  };
  const json = async (path, options) => readJson(await request(path, options));
  const privateImage = async (path) => {
    if (!path.startsWith(playerApi + "/")) throw new Error("Недоступное изображение.");
    const response = await request(path.slice(playerApi.length));
    const blob = await response.blob();
    if (!active()) return null;
    const url = URL.createObjectURL(blob);
    screen.images.add(url);
    return url;
  };
  return {
    active, content, actions, route, navigate, request, json,
    onCleanup: (cleanup) => screen.cleanups.add(cleanup),
    openProfile: (region, open, character, onDossierDraft) => mountProfile({
      ...screenContext(screen, route), content: region, actions: node("div"),
      active: () => active() && open(), inline: true, onDossierDraft,
    }, character),
    setTitle: (title) => { if (active()) heading.textContent = title; },
    dossier: async () => (await json("/dossier")).character,
    privateImage,
    image: (id) => privateImage(playerApi + "/attachments/" + encodeURIComponent(id) + "/image"),
    releaseImage: (url) => {
      if (screen.images.delete(url)) URL.revokeObjectURL(url);
    },
    handleAuth: (failure) => {
      if (!active()) return true;
      if (failure.status !== 401 && failure.status !== 403) return false;
      closeAccess(failure);
      return true;
    },
  };
}

async function render(focus = false) {
  if (!sessionReady) return;
  clearScreen();
  if (focus) window.scrollTo(0, 0);
  const route = readRoute();
  const descriptor = routes[route.name];
  const screen = {controller: new AbortController(), images: new Set(), cleanups: new Set()};
  current = screen;
  const context = screenContext(screen, route);
  heading.textContent = descriptor.title;
  for (const link of nav.querySelectorAll("a")) {
    if (link.dataset.route === (descriptor.nav || route.name)) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  reportError();
  status.textContent = "Загружаем раздел…";
  status.hidden = false;
  try {
    await descriptor.mount(context);
  } catch (failure) {
    if (context.handleAuth(failure)) return;
    reportError(failure.message, () => render());
  } finally {
    if (context.active()) {
      status.hidden = true;
      if (focus && !route.section) heading.focus({preventScroll: true});
    }
  }
}

async function enter() {
  reportError();
  status.textContent = "Открываем личный кабинет…";
  status.hidden = false;
  try {
    const membership = await readJson(await apiRequest(playerApi + "/session"));
    atlasLink.hidden = !membership.world_map_url;
    if (membership.world_map_url) atlasLink.href = membership.world_map_url;
    const expires = dateLabel(membership.expires_at);
    access.textContent = membership.source === "administrator"
      ? "Доступ по роли"
      : expires ? "SHINOBIPASS до " + expires : "SHINOBIPASS активен";
    access.hidden = false;
    nav.hidden = false;
    sessionReady = true;
    await render();
  } catch (failure) {
    closeAccess(failure);
  }
}

async function mountNewRequest(context) {
  const character = await context.dossier();
  if (!context.active()) return;
  context.actions.append(routeLink("Мои заявки", "requests", "player-button"));
  if (!character) {
    empty(context.content, "Подать игровую заявку можно после одобрения досье персонажа.");
    return;
  }
  const choices = node("div", "", "player-request-choices");
  for (const [title, description, target] of [
    ["Профиль", "Имя, параметры персонажа, анкета и посты происхождения", "dossier/overview"],
    ["Характеристики", "Базовые значения и бонусы", "dossier/stats"],
    ["Снаряжение", "Добавление и изменение предметов", "dossier/equipment"],
    ["Боевые техники", "Получение и снятие техник", "dossier/combat"],
    ["Социальные техники", "Получение и снятие техник", "dossier/social"],
    ["Особенности", "Добавление и изменение личных особенностей", "dossier/features"],
    ["Стадии способностей", "Заявка на изменение стадии с основанием", "dossier/genomes"],
    ["Статистика", "Итоги боёв и миссий", "dossier/statistics"],
    ["Игровой пост", "Ссылка на соло- или соролевой пост", "post"],
  ]) {
    const link = routeLink("", target, "player-card player-request-choice");
    link.append(node("strong", title), node("span", description, "player-muted"));
    choices.append(link);
  }
  context.content.append(choices);
}

retryButton.addEventListener("click", () => retryAction?.());
document.addEventListener("click", (event) => {
  if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
    return;
  }
  const target = event.target.closest("a[data-route]");
  if (!target) return;
  event.preventDefault();
  navigate(target.dataset.route);
});
document.querySelector(".player-skip").addEventListener("click", (event) => {
  event.preventDefault();
  heading.focus();
});
window.addEventListener("popstate", () => render(true));
guardDraftNavigation(
  () => hasFormDrafts() || hasSectionDrafts() || hasRawDossierDrafts(),
  "В кабинете остались черновики. Несохранённые в них правки могут потеряться при переходе.",
);

if (startTelegram()) {
  enter();
} else {
  status.hidden = true;
  reportError("Открой личный кабинет из бота в Telegram.");
}
