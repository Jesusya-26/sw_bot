/** Route the administration workspace and mount its operational screens. */
import {apiRequest, readJson, startTelegram} from "./telegram.js";
import {confirmAction} from "./app-confirmation.js";
import {createWorkspaceForm} from "./admin-workspace-form.js";
import {mountAdminAttachments} from "./admin-attachments.js";
import {mountRequests, renderReview} from "./admin-requests.js";
import {mountPassContent} from "./admin-pass-content.js";
import {mountAdminUsers} from "./admin-users.js";
import {missionOperations} from "./admin-mission-operations.js";
import {mountVillageManagement} from "./admin-village-manage.js";
import {routeLink, villageScene} from "./player-ui.js";
import {mountBuildings, renderBuildingArticle, villageViewSwitch, withVillageView} from "./village-browser.js";
import {villageMapUrl} from "./village-map-location.js";

const imageTypes = new Set(["image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"]);
const sections = {
  overview: {title: "Обзор", icon: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z"},
  requests: {
    title: "Очередь заявок",
    description: "Проверяй анкеты и заявки в пределах своих полномочий.",
    icon: "M8 5H5v16h14V5h-3 M8 3h8v4H8z M8 12h8 M8 16h5",
  },
  characters: {
    title: "Персонажи", description: "Досье, игровой статус и операции с персонажами.",
    icon: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21v-2a8 5 0 0 1 16 0v2",
  },
  villages: {
    title: "Деревни", description: "Состав деревень и доступные административные операции.",
    icon: "m2 11 6-5 5 4 4-6 5 6 M4 11v9h16v-9 M10 20v-5h4v5",
  },
  missions: {
    title: "Миссии", description: "Список миссий и управление заданиями.",
    icon: "M5 22V3 M5 4c5-5 9 4 15 0v11c-6 4-10-5-15 0",
  },
  catalog: {
    title: "Справочники", description: "Предметы, техники, кланы, стихии и способности.",
    href: "/app/admin/catalog", icon: "M6 2h14v20H6a3 3 0 0 1-3-3V5a3 3 0 0 1 3-3ZM3 18h17 M8 7h7 M8 11h5",
  },
  "catalog-import": {
    title: "Пакетный импорт", description: "Загрузка записей с проверкой перед сохранением.",
    href: "/app/admin/catalog/import", icon: "M12 16V3 M7 8l5-5 5 5 M4 15v6h16v-6",
  },
  users: {
    title: "Пользователи и права", description: "Роли пользователей и управление SHINOBIPASS.",
    icon: "M14 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM4 20v-2c0-5 14-5 14 0v2 M18 5a3 3 0 0 1 0 6 M21 17v3",
  },
  publications: {
    title: "Ранний доступ и контент", description: "Публикации и материалы SHINOBIPASS.",
    icon: "M4 3h16v18H4z M8 8h8 M8 12h8 M8 16h4",
  },
};
const navigationGroups = [
  ["overview", "requests", "characters", "villages", "missions"],
  ["catalog", "catalog-import", "users", "publications"],
];
const routeDescription = {overview: "Заявки и управление игровой базой."};
const arrow = "M4 12h15 M13 6l6 6-6 6";
const find = (id) => document.getElementById(id);
const navigation = find("admin-navigation");
const navToggle = find("section-toggle");
const navTitle = find("mobile-section");
const role = find("admin-role");
const session = find("admin-session");
const heading = find("workspace-heading");
const description = find("section-description");
const breadcrumb = find("admin-breadcrumb");
const home = find("admin-home");
const breadcrumbRoot = find("admin-breadcrumb-root");
const status = find("admin-status");
const errorPanel = find("admin-error-panel");
const error = find("admin-error");
const reload = find("reload-section");
const alerts = find("admin-alerts");
const overview = find("admin-overview");
const requests = find("native-requests");
const requestsBack = find("requests-back");
const characterModel = find("character-model-settings");
const cards = find("admin-cards");
const input = find("admin-input");
const fileUrls = new Set();
const cardCleanups = new Set();

let view;
let activeSection = "overview";
let activeCharacter;
let activeDestination;
let available = [];
let requestMode = "table";
let busy = false;
const workspaceForm = createWorkspaceForm(input, {getView: () => view, submit: next, labelText});

function element(tag, value, className = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value) node.textContent = value;
  if (tag === "button") node.type = "button";
  return node;
}

function icon(d) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "admin-icon");
  const path = document.createElementNS(namespace, "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}

function labelText(value) {
  const text = String(value ?? "");
  return text.replace(/^[\s\p{Extended_Pictographic}\uFE0F]+/u, "").trim() || text.trim();
}

function toggleNavigation(expanded) {
  navigation.classList.toggle("is-expanded", expanded);
  navToggle.setAttribute("aria-expanded", String(expanded));
}

function sectionLink(key, className, content) {
  const item = sections[key];
  const link = element("a", "", className);
  link.href = item.href || "#" + key;
  link.append(...content);
  if (!item.href) {
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      selectSection(key);
    });
  }
  return link;
}

function renderNavigation(isSuperadmin) {
  navigation.replaceChildren();
  for (const group of navigationGroups) {
    const list = element("ul", "", "admin-nav-group");
    for (const key of group.filter((item) => available.includes(item))) {
      const item = sections[key];
      const link = sectionLink(key, "admin-nav-link", [icon(item.icon), element("span", item.title)]);
      if (key === activeSection) link.setAttribute("aria-current", "page");
      const row = element("li");
      row.append(link);
      list.append(row);
    }
    if (list.childElementCount) navigation.append(list);
  }
  const isVillageAdmin = available.includes("characters");
  role.textContent = isSuperadmin ? "Суперадминистратор" : isVillageAdmin ? "Администратор деревни" : "Анкетолог";
  role.hidden = navigation.hidden = navToggle.hidden = session.hidden = false;
}

async function showCount(output) {
  try {
    const response = await apiRequest("/app/admin/requests?status=pending&summary=true");
    const {total} = await readJson(response);
    if (!output.isConnected || !Number.isSafeInteger(total) || total < 0) return;
    output.prepend(element("strong", String(total)));
    output.hidden = false;
  } catch {
    // The navigation stays available even if the optional count cannot be loaded.
  }
}

function renderOverview() {
  overview.replaceChildren();
  if (available.includes("requests")) {
    const article = element("article", "", "admin-priority");
    const text = element("div");
    const caption = available.includes("characters") ? "Анкеты персонажей и заявки игроков." : "Анкеты новых персонажей.";
    text.append(
      element("h2", "На проверку"),
      element("p", caption),
      sectionLink("requests", "admin-primary", [element("span", "Открыть очередь"), icon(arrow)]),
    );
    const pending = element("div", "", "admin-pending");
    pending.hidden = true;
    pending.append(element("span", "Ожидают решения"));
    article.append(text, pending);
    overview.append(article);
    showCount(pending);
  }
  const shortcuts = available.filter((key) => !["overview", "requests"].includes(key));
  if (!shortcuts.length) return;
  const section = element("section", "", "admin-shortcuts");
  const title = element("h2", "Управление");
  const list = element("ul", "", "admin-shortcut-list");
  for (const key of shortcuts) {
    const item = sections[key];
    const summary = element("span");
    summary.append(element("strong", item.title), element("small", item.description));
    const row = element("li");
    row.append(sectionLink(key, "admin-shortcut", [icon(item.icon), summary, icon(arrow)]));
    list.append(row);
  }
  section.append(title, list);
  overview.append(section);
}

function safeLink(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const url = new URL(value, location.origin);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return null;
    return url;
  } catch {
    return null;
  }
}

function renderControl(item) {
  const label = labelText(item.text);
  if (typeof item.action === "string" && item.action) {
    const button = element("button", label, "admin-control");
    button.addEventListener("click", () => next({view, action: item.action}));
    return button;
  }
  const url = safeLink(item.url);
  if (!url) return null;
  const link = element("a", label, "admin-control");
  link.href = url.href;
  if (url.origin !== location.origin) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const telegram = window.Telegram?.WebApp;
    if (url.hostname === "t.me" && url.protocol === "https:" && telegram?.openTelegramLink) {
      link.addEventListener("click", (event) => {
        if (event.defaultPrevented || busy) return;
        telegram.openTelegramLink(url.href);
        event.preventDefault();
      });
    }
  }
  return link;
}

function fileUrl(bytes, type) {
  const url = URL.createObjectURL(new Blob([bytes], {type}));
  fileUrls.add(url);
  return url;
}

function fileBytes(file) {
  return Uint8Array.from(atob(file.data), (character) => character.charCodeAt(0));
}

function renderFile(file) {
  const attachment = element("div", "", "admin-file");
  const name = file.name || "Вложение";
  try {
    const bytes = fileBytes(file);
    if (file.preview && imageTypes.has(file.media_type)) {
      const image = element("img");
      image.src = fileUrl(bytes, file.media_type);
      image.alt = name;
      attachment.append(image);
    }
    const download = element("a", "Скачать " + name, "admin-control");
    download.href = fileUrl(bytes, "application/octet-stream");
    download.download = name;
    attachment.append(download);
  } catch {
    attachment.textContent = "Не удалось открыть вложение «" + name + "».";
  }
  return attachment;
}

function renderText(article, value) {
  const [first, ...lines] = value.trim().split("\n");
  const title = labelText(first);
  const body = lines.length && title.length < 100 ? lines.join("\n").trim() : value.trim();
  if (lines.length && title.length < 100) article.append(element("h2", title));
  if (!body) return;
  const paragraph = element("p");
  let offset = 0;
  for (const match of body.matchAll(/https?:\/\/[^\s<>"«»]+/giu)) {
    const raw = match[0].replace(/[.,;!?]+$/u, "");
    const url = safeLink(raw);
    if (!url) continue;
    const link = element("a", raw);
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    paragraph.append(body.slice(offset, match.index), link);
    offset = match.index + raw.length;
  }
  paragraph.append(body.slice(offset));
  article.append(paragraph);
}

function catalogSearch(query) {
  const searchForm = element("form", "", "admin-picker-line");
  const searchLabel = element("label", "Название");
  const search = element("input");
  search.type = "search";
  search.maxLength = 100;
  search.value = query;
  search.placeholder = "Введи часть названия";
  searchLabel.append(search);
  const searchButton = element("button", "Найти");
  searchButton.type = "submit";
  searchForm.append(searchLabel, searchButton);
  searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    next({view, lookup_query: search.value}, {focusPicker: true});
  });
  return searchForm;
}

function villagePicker(entries) {
  const panel = element("div", "", "admin-village-picker");
  for (const entry of entries) {
    const name = labelText(entry.text);
    const scene = villageScene(name);
    const card = element("button", "", "admin-village-card");
    if (scene) card.dataset.scene = scene;
    card.append(element("span", name));
    card.addEventListener("click", () => next({view, action: entry.action}, {focus: true}));
    panel.append(card);
  }
  return panel;
}

function renderChoicePicker(picker) {
  const pickerPanel = element("section", "", "admin-picker");
  if (picker.kind === "village") {
    if (picker.entries.length) return villagePicker(picker.entries);
    pickerPanel.append(element("p", "Твоей роли пока недоступна ни одна деревня для управления.", "admin-picker-empty"));
    return pickerPanel;
  }
  if (picker.kind) pickerPanel.append(element("h2", "Выбор записи"));
  if (picker.query !== null) pickerPanel.append(catalogSearch(picker.query));
  if (!picker.entries.length) {
    pickerPanel.append(element("p", picker.query !== null
      ? "Записей не найдено. Попробуй изменить запрос."
      : "Для этого действия нет доступных вариантов. Вернись к предыдущему шагу.", "admin-picker-empty"));
    return pickerPanel;
  }
  if (!picker.kind && picker.entries.length === 1) {
    const entry = picker.entries[0];
    pickerPanel.append(nativeAction(entry, labelText(entry.text), "admin-primary"));
    return pickerPanel;
  }
  const form = element("form", "", "admin-picker-line");
  const label = element("label", picker.kind ? "Запись" : "Вариант");
  const select = element("select");
  select.required = true;
  const placeholder = element("option", "Выбери из списка");
  placeholder.value = "";
  placeholder.disabled = true;
  placeholder.selected = true;
  select.append(placeholder);
  for (const entry of picker.entries) {
    const option = element("option", labelText(entry.text));
    option.value = entry.action;
    select.append(option);
  }
  label.append(select);
  const submit = element("button", "Выбрать", "admin-primary");
  submit.type = "submit";
  form.append(label, submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (select.value) next({view, action: select.value}, {focus: true});
  });
  pickerPanel.append(form);
  return pickerPanel;
}

async function renderCharacterSection(container, card, portrait, updateTools) {
  try {
    const base = "/app/admin/characters/" + encodeURIComponent(card.character_id);
    const path = base + "/dossier/" + encodeURIComponent(card.dossier_section);
    const [response, {renderReadOnlySection}] = await Promise.all([
      apiRequest(path),
      import("./player-dossier-view.js"),
    ]);
    const data = await readJson(response);
    if (!container.isConnected) return;
    renderReadOnlySection(container, data, portrait);
    updateTools(data);
    if (data.editable) mountAdminDossierEditor(container.firstElementChild, data, base, path, String(card.character_id));
  } catch (failure) {
    if (container.isConnected) container.textContent = failure.message;
  }
}

function mountAdminDossierEditor(view, data, base, profilePath, characterId) {
  const bar = element("div", "", "admin-dossier-editbar");
  const subject = element("strong", data.name);
  subject.hidden = true;
  const status = element("p", "", "admin-muted");
  status.setAttribute("role", "status");
  const edit = element("button", "Редактировать");
  const raw = element("button", "Редактировать в RAW");
  const target = element("button", "Импортировать целевое досье");
  const editor = element("div", "", "admin-dossier-editor");
  editor.id = "admin-dossier-section-editor";
  editor.hidden = true;
  edit.setAttribute("aria-controls", editor.id);
  edit.setAttribute("aria-expanded", "false");
  raw.dataset.dossierEditor = "raw";
  target.dataset.dossierEditor = "target";
  edit.type = "button";
  for (const control of [raw, target]) {
    control.type = "button";
    control.setAttribute("aria-controls", editor.id);
    control.setAttribute("aria-expanded", "false");
  }
  const overview = data.section.key === "overview";
  const stages = overview && data.has_stages ? element("button", "Изменить стадию") : null;
  const readOnly = [...view.children];
  let version = 0;
  let mode = null;
  let trigger = edit;
  const json = async (path, options) => readJson(await apiRequest(base + path, options));
  const reset = () => {
    version += 1;
    mode = null;
    editor.hidden = true;
    editor.replaceChildren();
    subject.hidden = true;
    edit.textContent = "Редактировать";
    edit.setAttribute("aria-expanded", "false");
    raw.hidden = target.hidden = false;
    for (const control of [raw, target]) control.setAttribute("aria-expanded", "false");
    if (stages) stages.disabled = false;
    for (const child of readOnly) child.hidden = false;
  };
  const open = async (section, button) => {
    const current = ++version;
    mode = section;
    trigger = button;
    for (const child of readOnly) child.hidden = true;
    subject.hidden = false;
    editor.hidden = false;
    const loading = element("p", "Загружаем поля…", "admin-muted");
    editor.replaceChildren(loading);
    edit.textContent = "Закрыть редактор";
    edit.setAttribute("aria-expanded", "true");
    status.textContent = "";
    const textEditor = section === "raw" || section === "target";
    raw.hidden = target.hidden = textEditor;
    if (textEditor) button.setAttribute("aria-expanded", "true");
    if (stages) stages.disabled = true;
    const active = () => editor.isConnected && version === current;
    const context = {
      active, json, admin: true, inline: true, content: editor,
      handleAuth: () => false,
      dossier: async () => (await readJson(await apiRequest(profilePath))).character,
      onCompleted: () => {
        if (!active()) return;
        reset();
        status.textContent = "Изменения отправлены на рассмотрение.";
        trigger.focus();
      },
    };
    try {
      if (section === "overview") {
        const {mountProfile} = await import("./player-forms.js");
        if (active()) await mountProfile(context, data.character);
      } else if (textEditor) {
        const {mountRawDossier, mountTargetDossier} = await import("./player-dossier-work.js");
        if (active()) {
          const character = {id: characterId};
          if (section === "raw") mountRawDossier(context, character, data.section.key);
          else mountTargetDossier(context, character);
          editor.querySelector("h2")?.focus();
        }
      } else {
        const {mountSectionEditor} = await import("./player-section-editor.js");
        if (active()) await mountSectionEditor(context, editor, section);
      }
      loading.remove();
      if (active() && button === stages) editor.querySelector("select, input")?.focus({preventScroll: true});
    } catch (failure) {
      if (active()) editor.textContent = failure.message;
    }
  };
  edit.addEventListener("click", () => {
    if (mode) {
      reset();
      trigger.focus();
    } else open(data.section.key, edit);
  });
  raw.addEventListener("click", () => open("raw", raw));
  target.addEventListener("click", () => open("target", target));
  bar.append(subject, edit, raw, target, status);
  if (stages) {
    stages.type = "button";
    stages.setAttribute("aria-controls", editor.id);
    stages.addEventListener("click", () => open("genomes", stages));
    const development = view.querySelector("[data-development=genomes]")
      ?? view.querySelector("[data-development=elements]");
    development?.append(stages);
  }
  view.prepend(bar, editor);
}

function nativeAction(control, label, css = "") {
  const button = element("button", label, css);
  button.addEventListener("click", () => next({view, action: control.action}, {
    focus: true, saveHistory: ["char", "mission", "village"].includes(control.intent),
  }));
  return button;
}

function rosterTable(headers, records, emptyLabel, {compact = false} = {}) {
  if (!records.length) return element("p", emptyLabel, "admin-muted");
  const table = element("table", "", "admin-roster-table");
  if (compact) {
    table.classList.add("admin-roster-compact");
    table.setAttribute("role", "table");
  }
  const head = table.createTHead();
  const header = head.insertRow();
  for (const title of headers) {
    const cell = element("th", title);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  if (compact) {
    head.setAttribute("role", "rowgroup");
    header.setAttribute("role", "row");
    body.setAttribute("role", "rowgroup");
  }
  for (const [name, ...facts] of records) {
    const row = body.insertRow();
    const label = element("th");
    label.scope = "row";
    if (compact) {
      row.setAttribute("role", "row");
      label.setAttribute("role", "rowheader");
    }
    if (typeof name === "string") label.textContent = name;
    else label.append(name);
    row.append(label);
    facts.forEach((value, index) => {
      const cell = element("td", value ?? "—");
      if (compact) {
        const caption = element("span", headers[index + 1], "admin-roster-caption");
        caption.setAttribute("aria-hidden", "true");
        cell.setAttribute("role", "cell");
        cell.prepend(caption);
      }
      row.append(cell);
    });
  }
  return table;
}

const characterDirectory = {filters: {archived: "false"}, cursors: [""]};
const characterStatuses = {active: "Активный", archived: "Архив", dead: "Погиб", rejected: "Отклонён"};

function renderCharacterRoster(panel) {
  const toolbar = element("form", "", "admin-directory-filters admin-character-filters");
  const label = element("label", "Имя персонажа");
  const search = element("input");
  search.type = "search";
  search.maxLength = 128;
  search.name = "q";
  search.value = characterDirectory.filters.q || "";
  label.append(search);
  const statusLabel = element("label", "Статус");
  const statusPicker = element("select");
  statusPicker.name = "archived";
  statusPicker.append(new Option("Активные", "false"), new Option("Неактивные", "true"));
  statusPicker.value = characterDirectory.filters.archived;
  statusLabel.append(statusPicker);
  toolbar.append(label, statusLabel);
  const choices = [
    ["village_id", "Деревня", "Все деревни"],
    ["rank_id", "Ранг", "Все ранги"],
    ["class_id", "Класс", "Все классы"],
    ["clan_id", "Клан", "Все кланы"],
  ].map(([name, title, placeholder]) => {
    const field = element("label", title);
    const select = element("select");
    select.name = name;
    select.append(new Option(placeholder, ""));
    field.append(select);
    toolbar.append(field);
    return {select, placeholder};
  });
  const actions = element("div", "", "admin-directory-actions");
  const submit = element("button", "Найти", "admin-primary");
  submit.type = "submit";
  const reset = element("button", "Сбросить");
  reset.type = "button";
  actions.append(submit, reset);
  toolbar.append(actions);
  const results = element("div");
  const notice = element("p", "", "admin-muted admin-directory-notice");
  notice.setAttribute("role", "status");
  const pagination = element("nav", "", "admin-directory-pagination");
  pagination.setAttribute("aria-label", "Страницы списка персонажей");
  const previous = element("button", "Назад");
  const pageNumber = element("span");
  const forward = element("button", "Далее");
  pagination.append(previous, pageNumber, forward);
  pagination.hidden = true;
  panel.append(toolbar, notice, results, pagination);
  let loading = false;
  let nextCursor;
  let choicesLoaded = false;

  async function load(filters, cursors) {
    if (loading) return;
    loading = true;
    submit.disabled = reset.disabled = previous.disabled = forward.disabled = true;
    panel.setAttribute("aria-busy", "true");
    notice.textContent = "Загружаем персонажей…";
    try {
      const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
      if (cursors.at(-1)) params.set("cursor", cursors.at(-1));
      const response = await apiRequest("/app/admin/characters/directory?" + params);
      const data = await readJson(response);
      if (!panel.isConnected) return;
      characterDirectory.filters = filters;
      characterDirectory.cursors = cursors;
      if (!choicesLoaded) {
        for (const {select, placeholder} of choices) {
          select.replaceChildren(new Option(placeholder, ""), ...data.choices[select.name]
            .map(({name, id}) => new Option(name, id)));
          select.value = filters[select.name] || "";
        }
        choicesLoaded = true;
      }
      const records = data.items.map((entry) => [
        entry.can_open_dossier ? routeLink(entry.name, "characters/" + entry.id, "admin-record-link") : entry.name,
        entry.village, entry.rank, characterStatuses[entry.status],
      ]);
      results.replaceChildren(rosterTable(
        ["Персонаж", "Деревня", "Ранг", "Статус"], records, "Персонажи не найдены.", {compact: true},
      ));
      nextCursor = data.next_cursor;
      pageNumber.textContent = "Страница " + cursors.length;
      notice.textContent = "";
    } catch (failure) {
      notice.textContent = failure.message;
    } finally {
      loading = false;
      submit.disabled = reset.disabled = false;
      previous.disabled = characterDirectory.cursors.length <= 1;
      forward.disabled = !nextCursor;
      pagination.hidden = previous.disabled && forward.disabled;
      panel.removeAttribute("aria-busy");
    }
  }

  toolbar.addEventListener("submit", (event) => {
    event.preventDefault();
    load({...Object.fromEntries(new FormData(toolbar)), q: search.value.trim()}, [""]);
  });
  reset.addEventListener("click", () => {
    toolbar.reset();
    load({archived: "false"}, [""]);
  });
  previous.addEventListener("click", () => load(characterDirectory.filters, characterDirectory.cursors.slice(0, -1)));
  forward.addEventListener("click", () => load(characterDirectory.filters, [...characterDirectory.cursors, nextCursor]));
  load(characterDirectory.filters, characterDirectory.cursors);
}

function renderMissionRoster(panel, data, controls) {
  const create = controls.find(({intent}) => intent === "mnew");
  if (create) {
    const toolbar = element("div", "", "admin-roster-header");
    const link = element("a", "Создать миссию", "admin-primary");
    link.href = "#missions/new";
    toolbar.append(link);
    panel.append(toolbar);
  }
  const records = data.entries.map((entry) => {
    const open = controls.find(({intent, target}) => intent === "mission" && target === entry.id);
    return [open ? nativeAction(open, entry.title, "admin-record-link") : entry.title,
      entry.rank, entry.village, entry.status, entry.participants + " / " + entry.capacity];
  });
  panel.append(rosterTable(["Миссия", "Ранг", "Деревня", "Статус", "Участники"], records, "Миссий пока нет.", {compact: true}));
  const links = element("div", "", "admin-roster-header");
  const previous = data.offset > 0 && controls.find((item) =>
    item.intent === "missions" && item.target === "admin" && item.offset === Math.max(0, data.offset - 10));
  const more = controls.find((item) =>
    item.intent === "missions" && item.target === "admin" && item.offset === data.offset + 10);
  if (previous) links.append(nativeAction(previous, "Предыдущая страница"));
  if (more) links.append(nativeAction(more, "Следующая страница"));
  if (links.childElementCount) panel.append(links);
}

function mountMissionCreation(issuingVillage) {
  const article = element("article", "", "admin-document admin-native-document");
  const back = routeLink(
    issuingVillage ? "К миссиям деревни" : "Все миссии",
    issuingVillage ? "villages/" + issuingVillage + "/manage/missions" : "missions",
    "admin-record-link",
  );
  const feedback = element("p", "Загружаем параметры…", "admin-muted");
  feedback.setAttribute("role", "status");
  article.append(back, feedback);
  async function load() {
    try {
      const response = await apiRequest("/app/admin/missions/create-options");
      const options = await readJson(response);
      if (!article.isConnected) return;
      const form = element("form", "", "admin-mission-form admin-mission-create");
      const title = element("input");
      title.required = true;
      title.maxLength = 256;
      const village = element("select");
      village.required = true;
      const placeholder = new Option("Выбрать деревню", "", true, true);
      placeholder.disabled = true;
      village.append(placeholder, ...options.villages.map((entry) => new Option(entry.name, entry.id)));
      if (options.global) village.append(new Option("Все деревни", "all"));
      if (options.villages.length === 1 && !options.global) village.value = options.villages[0].id;
      if (options.villages.some((entry) => entry.id === issuingVillage)) village.value = issuingVillage;
      const kind = element("select");
      kind.append(...Object.entries(options.kinds).map(([key, name]) => new Option(name, key)));
      const rank = element("select");
      rank.append(...["D", "C", "B", "A", "S"].map((value) => new Option(value, value)));
      const capacity = element("input");
      capacity.type = "number";
      capacity.required = true;
      capacity.min = "1";
      capacity.max = "1000";
      const description = element("textarea");
      description.rows = 6;
      description.maxLength = 16000;
      for (const [label, field, wide] of [
        ["Название", title, true], ["Деревня", village, false], ["Тип миссии", kind, false],
        ["Ранг", rank, false], ["Максимум участников", capacity, false], ["Описание", description, true],
      ]) {
        const wrapper = element("label", label, wide ? "admin-mission-wide" : "");
        wrapper.append(field);
        form.append(wrapper);
      }
      const recipients = element("fieldset", "", "admin-mission-recipients admin-mission-wide");
      recipients.append(
        element("legend", "Кого уведомить о создании"),
        element("p", "Выберите деревни. Уведомление получат игроки с действующими персонажами в них. Набор на миссию публикуется отдельно.", "admin-muted"),
      );
      const checkboxes = element("div", "", "admin-mission-recipient-list");
      for (const entry of options.villages) {
        const label = element("label");
        const checkbox = element("input");
        checkbox.type = "checkbox";
        checkbox.name = "notification_village_ids";
        checkbox.value = entry.id;
        label.append(checkbox, element("span", entry.name));
        checkboxes.append(label);
      }
      recipients.append(checkboxes);
      form.append(recipients);
      const error = element("p", "", "admin-mission-error admin-mission-wide");
      error.setAttribute("role", "alert");
      const submit = element("button", "Создать миссию", "admin-primary");
      submit.type = "submit";
      form.append(error, submit);
      const submissionKey = crypto.randomUUID();
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submit.disabled) return;
        submit.disabled = true;
        error.textContent = "";
        try {
          const result = await apiRequest("/app/admin/missions", {method: "POST", body: JSON.stringify({
            title: title.value.trim(), description: description.value, mission_rank: rank.value,
            mission_kind: kind.value, village_id: village.value === "all" ? null : village.value,
            max_participants: capacity.valueAsNumber, submission_key: submissionKey,
            notification_village_ids: new FormData(form).getAll("notification_village_ids"),
          })});
          const mission = await readJson(result);
          if (article.isConnected) await selectSection("missions", {missionId: mission.id});
        } catch (failure) {
          error.textContent = failure.message;
        } finally {
          if (submit.isConnected) submit.disabled = false;
        }
      });
      feedback.replaceWith(form);
    } catch (failure) {
      if (!article.isConnected) return;
      feedback.textContent = failure.message;
      const retry = element("button", "Повторить загрузку", "admin-record-link");
      retry.addEventListener("click", () => {
        retry.remove();
        feedback.textContent = "Загружаем параметры…";
        load();
      });
      article.append(retry);
    }
  }
  queueMicrotask(load);
  return article;
}

function renderVillageBuildings(panel, data, {mode, entry}) {
  const overviewRoute = "villages/" + data.id;
  const directoryRoute = (currentMode) => overviewRoute + "/buildings/" + currentMode;
  const entryRoute = (id, currentMode = mode) => directoryRoute(currentMode) + "/" + id;
  const endpoint = "/app/admin/villages/" + data.id + "/buildings";
  const get = async (suffix) => readJson(await apiRequest(withVillageView(endpoint + suffix, mode)));
  const toolbar = element("div", "", "village-wiki-toolbar");
  toolbar.append(routeLink(entry ? "К сооружениям" : "К обзору деревни", entry ? directoryRoute(mode) : overviewRoute, "village-action"));
  toolbar.append(villageViewSwitch(mode, (label, currentMode) => routeLink(label,
    entry ? entryRoute(entry, currentMode) : directoryRoute(currentMode))));
  const content = element("section", "", entry ? "village-wiki-content" : "village-directory");
  panel.append(toolbar, content);
  if (!entry) {
    if (mode === "admin") {
      toolbar.append(routeLink("Управление сооружениями", overviewRoute + "/manage/buildings", "admin-control"));
      toolbar.append(routeLink("Добавить сооружение", overviewRoute + "/manage/buildings/new", "admin-primary"));
    }
    mountBuildings(content, get, {
      publicOnly: mode === "player", buildingRoute: entryRoute, directoryKey: data.id + ":" + mode, showTitle: false,
    });
    return;
  }
  async function load() {
    const message = element("p", "Загружаем сооружение…", "village-feedback");
    message.setAttribute("role", "status");
    content.replaceChildren(message);
    try {
      const building = await get("/" + entry);
      if (!content.isConnected) return;
      content.replaceChildren();
      renderBuildingArticle(content, building, {
        villageId: data.id,
        onCleanup: (callback) => cardCleanups.add(callback),
        loadImage: async (path) => {
          if (!path.startsWith(endpoint + "/" + entry + "/images/")) return null;
          const blob = await (await apiRequest(path)).blob();
          return content.isConnected ? fileUrl(blob, blob.type) : null;
        },
        manage: () => routeLink("Редактировать", overviewRoute + "/manage/buildings/" + entry, "village-wiki-edit"),
      });
    } catch (failure) {
      if (!content.isConnected) return;
      if (mode === "player" && [403, 404].includes(failure.status)) {
        message.textContent = "Это сооружение не отображается для игроков.";
        return;
      }
      message.textContent = failure.message;
      const retry = element("button", "Попробовать ещё раз", "village-action");
      retry.addEventListener("click", load);
      content.append(retry);
    }
  }
  load();
}

function renderVillageOverview(panel, data, controls) {
  const hero = element("header", "", "admin-village-overview");
  const scene = villageScene(data.name);
  if (scene) hero.dataset.scene = scene;
  const identity = element("div");
  identity.append(element("h2", data.full_name || data.name));
  if (data.leader_name) identity.append(element("p", "Глава · " + data.leader_name));
  hero.append(identity);
  panel.append(hero);
  if (data.description) panel.append(element("p", data.description, "admin-village-description"));
  const metrics = element("dl", "", "admin-village-metrics");
  const number = new Intl.NumberFormat("ru", {maximumFractionDigits: 1});
  const displayNumber = (value) => value == null ? "—" : number.format(value);
  const rows = [
    ["Шиноби", displayNumber(data.active_characters) + (data.shinobi_capacity != null ? " / " + number.format(data.shinobi_capacity) : "")],
    ["Команды", displayNumber(data.team_count)],
  ];
  if (data.budget_enabled) rows.push(["Казна", data.budget_ryo == null ? "Не подтверждена" : number.format(data.budget_ryo) + " рё"]);
  if (data.buildings_enabled) rows.push(
    ["Сооружения", number.format(Object.values(data.building_counts || {}).reduce((sum, count) => sum + count, 0))],
    ["Фермы", displayNumber(data.farm_count)], ["Шахты", displayNumber(data.mine_count)],
  );
  for (const [label, value] of rows) {
    const metric = element("div");
    metric.append(element("dt", label), element("dd", value));
    metrics.append(metric);
  }
  panel.append(metrics);
  const sections = element("nav", "", "admin-village-sections");
  sections.setAttribute("aria-label", "Разделы деревни");
  for (const item of controls) {
    if (item.intent === "vsection") {
      if (item.topic === "buildings") {
        const link = element("button", "Сооружения", "admin-section-link");
        link.addEventListener("click", () => { location.hash = `villages/${data.id}/buildings/admin`; });
        sections.append(link);
      } else if (item.topic === "map") {
        const link = element("a", "Карта", "admin-control admin-section-link");
        link.href = villageMapUrl(data.id);
        sections.append(link);
      } else {
        sections.append(routeLink(labelText(item.text), "villages/" + data.id + "/manage/" + item.topic,
          "admin-control admin-section-link"));
      }
    }
  }
  panel.append(sections);
  if (controls.some(({intent}) => ["vmanage", "vexport"].includes(intent))) {
    const tools = element("div", "", "admin-roster-header");
    if (controls.some(({intent}) => intent === "vmanage")) {
      tools.append(routeLink("Управление деревней", "villages/" + data.id + "/manage", "admin-primary"));
    }
    if (controls.some(({intent}) => intent === "vexport")) {
      tools.append(routeLink("Экспорт", "villages/" + data.id + "/manage/export", "admin-control"));
    }
    panel.append(tools);
  }
  if (data.awareness?.length) {
    const awareness = element("section");
    awareness.append(element("h3", "Осведомлённость"),
      rosterTable(["Деревня", "Уровень"], data.awareness.map((row) => [row.target_name, row.value + " / 10"]), ""));
    panel.append(awareness);
  }
}

const dossierTabs = {
  overview: "Основное", equipment: "Снаряжение", combat: "Боевые техники",
  social: "Социальные техники", stats: "Статы", statistics: "Статистика", features: "Особенности",
};

function renderDossierNavigation(article, card, openEditor) {
  const header = element("header", "", "admin-detail-header");
  const back = element("a", "← Все персонажи", "admin-record-link");
  back.href = "#characters";
  header.append(back);
  const actions = card.rows.flat().filter(({intent}) => !["sec", "char", "chars", "admin", "chgedit"].includes(intent));
  const canShowEditors = card.dossier_section === "overview";
  const editorItems = new Map();
  if (actions.length || canShowEditors) {
    const menu = element("details", "", "admin-command-menu");
    const list = element("ul");
    const summary = element("summary", "Действия");
    if (canShowEditors) {
      for (const [topic, label] of [["status", "Изменить статус"], ["class", "Изменить классы"], ["element", "Изменить стихии"]]) {
        const row = element("li");
        row.hidden = true;
        const control = element("button", label, "admin-record-link");
        control.dataset.characterTool = topic;
        control.addEventListener("click", () => {
          menu.open = false;
          openEditor(topic, summary);
        });
        row.append(control);
        list.append(row);
        editorItems.set(topic, row);
      }
    }
    for (const item of actions) {
      if (item.intent === "files") {
        const files = element("button", labelText(item.text), "admin-record-link");
        files.addEventListener("click", () => {
          menu.open = false;
          openEditor("files", summary);
        });
        const entry = element("li");
        entry.append(files);
        list.append(entry);
        continue;
      }
      const control = renderControl(item);
      if (!control) continue;
      control.className = "admin-record-link";
      const entry = element("li");
      entry.append(control);
      list.append(entry);
    }
    menu.append(summary, list);
    header.append(menu);
  }
  const tabs = element("nav", "", "admin-detail-tabs");
  tabs.setAttribute("aria-label", "Разделы досье");
  const chooser = element("label", "Раздел досье", "admin-detail-chooser");
  const select = element("select");
  const dossierRoute = "#characters/" + card.character_id + "/";
  for (const [key, title] of Object.entries(dossierTabs)) {
    const tab = element("a", title);
    tab.href = dossierRoute + key;
    if (key === card.dossier_section) tab.setAttribute("aria-current", "page");
    tab.addEventListener("click", (event) => {
      if (busy) event.preventDefault();
    });
    tabs.append(tab);
    select.add(new Option(title, key));
  }
  select.value = card.dossier_section;
  select.addEventListener("change", () => {
    if (busy) select.value = card.dossier_section;
    else location.hash = dossierRoute + select.value;
  });
  chooser.append(select);
  article.append(header, tabs, chooser);
  return ({can_manage: manage, editable}) => {
    for (const [topic, row] of editorItems) row.hidden = topic === "status" ? !manage : !editable;
  };
}

function renderMissionDetail(article, data, controls) {
  const back = element("a", "← Все миссии", "admin-record-link");
  back.href = "#missions";
  const header = element("header", "", "admin-detail-header");
  header.append(back, element("span", data.status, "admin-mission-status"));
  const details = element("section", "", "admin-mission-overview");
  details.append(element("h2", data.title));
  const summary = element("dl", "", "admin-mission-facts");
  for (const [label, value] of [
    ["Ранг", data.mission_rank], ["Деревня", data.village], ["Тип", data.mission_kind],
    ["Участники", data.participants.length + " / " + data.max_participants],
    ["Открытые заявки", String(data.pending)], ["Результат", data.result],
    ["Набор", data.published ? "Опубликован" : ""],
    ["Награды", data.reward == null ? "" : new Intl.NumberFormat("ru").format(data.reward) + " рё"],
  ]) {
    if (!value) continue;
    const fact = element("div");
    fact.append(element("dt", label), element("dd", value));
    summary.append(fact);
  }
  details.append(summary);
  if (data.description) details.append(element("p", data.description, "admin-mission-description"));
  if (data.cancellation_reason) details.append(element("p", "Причина отмены — " + data.cancellation_reason));
  const participants = element("section", "", "admin-mission-participants");
  participants.append(element("h3", "Участники"));
  if (data.participants.length) {
    const list = element("ul");
    for (const name of data.participants) list.append(element("li", name));
    participants.append(list);
  } else participants.append(element("p", "Пока никто не назначен.", "admin-muted"));

  const error = element("p", "", "admin-mission-error");
  error.setAttribute("role", "status");
  const endpoint = "/app/admin/missions/" + data.id;
  article.append(header, details, participants);
  if (data.editable) {
    const editor = element("details", "", "admin-mission-edit");
    const form = element("form", "", "admin-mission-form");
    const title = element("input");
    title.required = true;
    title.maxLength = 256;
    title.value = data.title;
    const description = element("textarea");
    description.rows = 5;
    description.maxLength = 16000;
    description.value = data.description;
    const rank = element("select");
    rank.append(...["D", "C", "B", "A", "S"].map((value) => new Option(value, value)));
    rank.value = data.mission_rank;
    const capacity = element("input");
    capacity.type = "number";
    capacity.min = String(Math.max(1, data.participants.length));
    capacity.max = "1000";
    capacity.required = true;
    capacity.value = String(data.max_participants);
    for (const [label, field, wide] of [
      ["Название", title, true], ["Ранг", rank, false], ["Максимум участников", capacity, false],
      ["Описание", description, true],
    ]) {
      const group = element("label", label, wide ? "admin-mission-wide" : "");
      group.append(field);
      form.append(group);
    }
    const save = element("button", "Сохранить изменения", "admin-primary");
    save.type = "submit";
    form.append(save);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (save.disabled) return;
      save.disabled = true;
      error.textContent = "";
      try {
        await apiRequest(endpoint, {method: "PATCH", body: JSON.stringify({
          revision: data.revision, title: title.value.trim(), description: description.value,
          mission_rank: rank.value, max_participants: capacity.valueAsNumber,
        })});
        if (article.isConnected) await selectSection("missions", {missionId: data.id});
      } catch (failure) {
        error.textContent = failure.message;
      } finally {
        if (save.isConnected) save.disabled = false;
      }
    });
    editor.append(element("summary", "Редактировать миссию"), form);
    article.append(editor);
  }

  const footer = element("div", "", "admin-mission-footer");
  const operations = missionOperations(data, controls, {
    apiRequest, superadmin: available.includes("users"),
    refresh: () => selectSection("missions", {missionId: data.id}),
  });
  if (operations) article.append(operations);
  if (controls.some(({intent}) => intent === "files")) {
    const files = element("div");
    const open = element("button", "Файлы миссии", "admin-control admin-mission-files-open");
    open.addEventListener("click", () => {
      open.hidden = true;
      mountAdminAttachments(files, apiRequest, {
        target: "mission", id: data.id, onCleanup: (clean) => cardCleanups.add(clean),
        onClose: () => { files.replaceChildren(); open.hidden = false; open.focus(); },
      });
    });
    footer.append(open);
    article.append(files);
  }
  for (const item of controls.filter(({intent}) => intent === "req")) {
    footer.append(routeLink(labelText(item.text), "requests/" + item.target, "admin-control"));
  }
  if (data.deletable && !data.pending) {
    const remove = element("button", "Удалить миссию", "admin-mission-delete");
    remove.addEventListener("click", async () => {
      if (remove.disabled || !await confirmAction({
        title: "Удалить миссию?",
        description: `Миссия «${data.title}» исчезнет из списков. Восстановить её через панель управления нельзя.`,
        confirmLabel: "Удалить миссию",
      }) || !article.isConnected) return;
      remove.disabled = true;
      error.textContent = "";
      try {
        await apiRequest(endpoint + "?revision=" + data.revision, {method: "DELETE"});
        if (article.isConnected) await selectSection("missions");
      } catch (failure) {
        error.textContent = failure.message;
      } finally {
        if (remove.isConnected) remove.disabled = false;
      }
    });
    footer.append(remove);
  } else {
    footer.append(element("p", data.pending ? "Для удаления обработайте открытые заявки."
      : "Действующую миссию нужно завершить или отменить перед удалением.", "admin-muted"));
  }
  article.append(error, footer);
}

function renderCard(card, options) {
  const article = element("article", "", "admin-document");
  if (card.workspace_view) {
    article.classList.add("admin-native-document");
    const controls = card.rows.flat();
    const data = card.workspace_view;
    if (data.kind === "characters") renderCharacterRoster(article);
    if (data.kind === "missions") renderMissionRoster(article, data, controls);
    if (data.kind === "mission") renderMissionDetail(article, data, controls);
    if (data.kind === "village") {
      if (options.villageManagement) {
        const root = element("div");
        article.append(root);
        mountNative(root, () => mountVillageManagement(root, {
          ...options.villageManagement, id: data.id, name: data.name, apiRequest,
        }));
      } else if (options.villagePage) renderVillageBuildings(article, data, options.villagePage);
      else renderVillageOverview(article, data, controls);
    }
    if (data.kind === "request_review") {
      renderReview(article, data, controls, {activate: (action) => next({view, action}), renderControl, renderText});
    }
    if (card.files?.length) {
      const files = element("div", "", "admin-files");
      files.append(...card.files.map(renderFile));
      article.append(files);
    }
    return article;
  }
  const nativeDossier = activeSection === "characters" && card.character_id && card.dossier_section;
  if (nativeDossier) {
    article.classList.add("admin-native-document");
    const section = element("div", "Загружаем раздел досье…");
    const tool = element("div");
    tool.hidden = true;
    const notice = element("p", "", "admin-muted");
    notice.setAttribute("role", "status");
    notice.hidden = true;
    const updateTools = renderDossierNavigation(article, card, (topic, trigger) => {
      const root = element("div", "Загружаем параметры…");
      const close = () => {
        tool.replaceChildren();
        tool.hidden = true;
        section.hidden = false;
        trigger.focus();
      };
      notice.hidden = true;
      section.hidden = true;
      tool.hidden = false;
      tool.replaceChildren(root);
      mountNative(root, async () => {
        const context = {
          characterId: card.character_id,
          kind: topic,
          onCancel: close,
          onCreated: () => {
            close();
            notice.textContent = "Заявка отправлена на рассмотрение.";
            notice.hidden = false;
          },
        };
        if (topic === "files") {
          root.replaceChildren();
          mountAdminAttachments(root, apiRequest, {
            target: "character", id: card.character_id, onCleanup: (clean) => cardCleanups.add(clean),
            onClose: (updated) => {
              if (updated) selectSection("characters", {characterId: card.character_id, characterSection: card.dossier_section});
              else close();
            },
          });
        } else if (topic === "status") {
          const {mountCharacterStatus} = await import("./admin-character-status.js");
          if (root.isConnected) {
            root.replaceChildren();
            await mountCharacterStatus(root, apiRequest, context);
          }
        } else {
          const {mountCharacterDevelopment} = await import("./admin-character-development.js");
          if (root.isConnected) {
            root.replaceChildren();
            await mountCharacterDevelopment(root, {...context, apiRequest, onClose: close});
          }
        }
      });
    });
    let image;
    if (card.dossier_section === "overview") {
      const portrait = card.files?.find((file) => file.preview && imageTypes.has(file.media_type));
      if (portrait) {
        try {
          const src = fileUrl(fileBytes(portrait), portrait.media_type);
          image = element("img", "", "admin-dossier-portrait");
          image.src = src;
          image.alt = "Портрет персонажа";
        } catch {
          // The dossier remains readable if the preview data is damaged.
        }
      }
    }
    article.append(notice, section, tool);
    renderCharacterSection(section, card, image, updateTools);
    return article;
  }
  article.classList.add("admin-workflow-panel");
  if (card.text?.trim()) {
    const content = element("div", "", "admin-workflow-summary");
    renderText(content, card.text);
    article.append(content);
  }
  if (card.picker) article.append(renderChoicePicker(card.picker));
  if (card.files?.length) {
    const files = element("div", "", "admin-files");
    files.append(...card.files.map(renderFile));
    article.append(files);
  }
  const items = (card.rows || []).flat();
  const footer = element("footer", "", "admin-workflow-footer");
  for (const item of items) {
    const control = renderControl(item);
    if (!control) continue;
    if (item.intent === "admin" || item.intent === "qback") control.className = "admin-record-link";
    footer.append(control);
  }
  if (footer.childElementCount) article.append(footer);
  return article;
}

function clearCards() {
  if (cards.contains(input)) cards.after(input);
  cards.replaceChildren();
  for (const cleanup of cardCleanups) cleanup();
  cardCleanups.clear();
  for (const url of fileUrls) URL.revokeObjectURL(url);
  fileUrls.clear();
}

function mountNative(root, mount) {
  queueMicrotask(async () => {
    if (!root.isConnected) return;
    try {
      await mount();
    } catch (failure) {
      if (root.isConnected) displayError(failure.message, true);
    }
  });
}

function render(response, options) {
  view = response.view;
  activeSection = Object.hasOwn(sections, response.section) ? response.section : "overview";
  available = (response.sections || []).filter((key) => Object.hasOwn(sections, key));
  if (!available.includes("overview")) available.unshift("overview");
  if (response.is_superadmin && !available.includes("catalog")) {
    available.splice(available.indexOf("users"), 0, "catalog", "catalog-import");
  }
  requestMode = response.request_queue ? "table" : options.requestMode ?? requestMode;
  const inOverview = activeSection === "overview";
  const table = activeSection === "requests" && requestMode === "table" && !response.input;
  const detail = activeSection === "requests" && !table;
  const nativeSection = ["users", "publications"].includes(activeSection);
  const creatingMission = activeSection === "missions" && options.createMission && response.cards.some(
    (card) => card.workspace_view?.kind === "missions" && card.rows.flat().some((row) => row.intent === "mnew"),
  );

  renderNavigation(response.is_superadmin);
  const review = response.cards.find((card) => card.workspace_view?.kind === "request_review")?.workspace_view;
  const villageTitle = options.villageManagement ? "Управление деревней" : options.villagePage && (options.villagePage.entry ? "Сооружение"
    : options.villagePage.mode === "player" ? "Развлекательные здания" : "Сооружения");
  const title = creatingMission ? "Новая миссия" : review ? "Заявка №" + review.id
    : detail ? "Проверка заявки" : villageTitle || sections[activeSection].title;
  heading.textContent = title;
  breadcrumb.textContent = title;
  navTitle.textContent = sections[activeSection].title;
  description.textContent = detail || creatingMission || villageTitle ? "" : routeDescription[activeSection] || sections[activeSection].description;
  description.hidden = !description.textContent;
  home.hidden = inOverview;
  breadcrumbRoot.hidden = !inOverview;
  requestsBack.hidden = !detail;
  const candidate = response.editing_character_id || response.cards.find((card) => card.character_id)?.character_id;
  activeCharacter = activeSection === "characters" && /^[1-9]\d{0,18}$/.test(candidate || "") ? candidate : null;
  const dossier = response.cards.find((card) => card.dossier_section);
  const detailView = response.cards.find((card) => ["mission", "village"].includes(card.workspace_view?.kind))?.workspace_view;
  const villageSuffix = options.villageManagement ? "/manage" +
    (options.villageManagement.section ? "/" + options.villageManagement.section : "") +
    (options.villageManagement.entry ? "/" + options.villageManagement.entry : "")
    : options.villagePage ? "/buildings/" + options.villagePage.mode + (options.villagePage.entry ? "/" + options.villagePage.entry : "") : "";
  activeDestination = nativeSection && options.userId ? "/" + options.userId
    : creatingMission ? "/new" + (options.createMission.villageId ? "/" + options.createMission.villageId : "")
    : activeCharacter ? "/" + activeCharacter + (dossier ? "/" + dossier.dossier_section : "")
    : review?.id || detailView?.id ? "/" + (review?.id || detailView.id) + villageSuffix : "";
  characterModel.hidden = !activeCharacter;
  if (activeCharacter) characterModel.href = "/app/admin/characters/" + activeCharacter + "/model";
  else characterModel.removeAttribute("href");

  overview.hidden = !inOverview;
  if (inOverview) renderOverview();
  else overview.replaceChildren();

  requests.hidden = !table;
  requests.replaceChildren();
  if (table) {
    const root = element("div");
    requests.append(root);
    mountRequests(root, {
      openRequest: (id) => selectSection("requests", {requestId: id}),
      onError: (failure) => {
        if (root.isConnected) displayError(failure?.message || String(failure));
      },
    }).catch((failure) => {
      if (root.isConnected) displayError(failure.message);
    });
  }

  clearCards();
  if (nativeSection) {
    const root = element("div", "", "admin-native-workspace");
    cards.append(root);
    mountNative(root, () => activeSection === "users"
      ? mountAdminUsers(root, apiRequest, {userId: options.userId, navigate: (target) => { location.hash = target; }})
      : mountPassContent(root, apiRequest));
  } else if (creatingMission) cards.append(mountMissionCreation(options.createMission.villageId));
  else if (!table) cards.append(...response.cards.map((card) => renderCard(card, options)).filter((card) => card.childElementCount));
  cards.hidden = !cards.childElementCount;
  alerts.replaceChildren(...response.alerts.map((message) => element("p", message)));
  alerts.hidden = !alerts.childElementCount;
  workspaceForm.render(table || nativeSection ? null : response.input, response.validation_error, review?.rejecting);
  if (!input.hidden && cards.childElementCount) {
    const documentPanel = cards.lastElementChild;
    const rejectionSlot = documentPanel.querySelector(".request-rejection-input");
    if (rejectionSlot) rejectionSlot.append(input);
    else documentPanel.insertBefore(input, documentPanel.querySelector(".admin-workflow-footer"));
  }
}

function setBusy(value) {
  busy = value;
  cards.setAttribute("aria-busy", String(value));
  cards.inert = input.inert = value;
  for (const control of [navToggle, requestsBack, reload]) {
    control.disabled = value;
  }
}

function displayError(message = "", retry = false) {
  error.textContent = message;
  errorPanel.hidden = !message;
  reload.hidden = !retry;
}

function route() {
  const [key] = location.hash.slice(1).split("/");
  return Object.hasOwn(sections, key) && !sections[key].href ? key : "overview";
}

function selectSection(key, {requestId, characterId, characterSection, villageId, villagePage, villageManagement,
  missionId, createMission, userId, saveHistory = true, focus = true} = {}) {
  toggleNavigation(false);
  const payload = requestId ? {section: key, request_id: requestId} : {section: key};
  if (characterId) payload.character_id = characterId;
  if (characterId && characterSection) payload.character_section = characterSection;
  if (villageId) payload.village_id = villageId;
  if (missionId) payload.mission_id = missionId;
  return next(payload, {
    requestMode: requestId ? "detail" : "table",
    createMission,
    villagePage,
    villageManagement,
    userId,
    saveHistory,
    focus,
  });
}

function selectFromHash(options) {
  const section = route();
  const [, digits, category, viewMode, building] = location.hash.slice(1).split("/");
  const id = /^[1-9]\d{0,18}$/.test(digits || "") ? digits : null;
  return selectSection(section, {
    ...options, requestId: section === "requests" ? id : null, characterId: section === "characters" ? id : null,
    characterSection: Object.hasOwn(dossierTabs, category) ? category : null,
    villageId: section === "villages" ? id : null, missionId: section === "missions" ? id : null,
    userId: section === "users" ? id : null,
    villageManagement: section === "villages" && id && category === "manage" ? {
      section: viewMode, entry: /^(?:[1-9]\d{0,18}|new)$/.test(building || "") ? building : null,
    } : null,
    villagePage: section === "villages" && id && category === "buildings" ? {
      mode: viewMode === "player" ? "player" : "admin", entry: /^[1-9]\d{0,18}$/.test(building || "") ? building : null,
    } : null,
    createMission: section === "missions" && digits === "new" ? {
      villageId: /^[1-9]\d{0,18}$/.test(category || "") ? category : null,
    } : null,
  });
}

async function next(payload, options = {}) {
  if (busy) return;
  setBusy(true);
  status.textContent = view ? "Обновляем…" : "Открываем админ-панель…";
  displayError();
  let focusTarget;
  let recoverVillage = false;
  let body;
  try {
    body = typeof payload === "function" ? await payload() : payload;
    const response = await apiRequest("/app/admin/next", {method: "POST", body: JSON.stringify(body)});
    const state = await readJson(response);
    render(state, options);
    const destination = "#" + activeSection + activeDestination;
    if (options.saveHistory && location.hash !== destination) history.pushState(null, "", destination);
    if (state.validation_error) focusTarget = body.upload ? workspaceForm.fileField : workspaceForm.textField;
    else if (state.input?.purpose === "rejection" || cards.querySelector(".request-review[data-rejecting='true']")) {
      focusTarget = workspaceForm.textField;
    }
    else if (options.focusPicker) {
      focusTarget = cards.querySelector(".admin-picker select") || cards.querySelector(".admin-picker input");
    } else if (options.focus) focusTarget = heading;
  } catch (failure) {
    const unauthorized = failure.status === 401 || failure.status === 403;
    recoverVillage = failure.status === 403 && Boolean(
      body?.village_id || (body?.action && activeSection === "villages")
    );
    if (recoverVillage) return;
    if (unauthorized) {
      clearCards();
      cards.hidden = input.hidden = navigation.hidden = navToggle.hidden = role.hidden = session.hidden = true;
      overview.hidden = requests.hidden = requestsBack.hidden = home.hidden = alerts.hidden = true;
      characterModel.hidden = true;
      characterModel.removeAttribute("href");
      overview.replaceChildren();
      requests.replaceChildren();
      workspaceForm.render(null);
      view = undefined;
    }
    displayError(unauthorized ? "Этот раздел недоступен. Проверь права доступа." : failure.message,
      failure.status === 409 || (unauthorized && Boolean(payload.section)));
  } finally {
    status.textContent = "";
    setBusy(false);
    if (recoverVillage) {
      history.replaceState(null, "", "#villages");
      await selectSection("villages", {saveHistory: false});
      if (view && activeSection === "villages") displayError("У тебя нет прав на управление этой деревней.");
    }
    if (focusTarget) focusTarget.focus({preventScroll: focusTarget === heading});
  }
}

navToggle.addEventListener("click", () => toggleNavigation(navToggle.getAttribute("aria-expanded") !== "true"));
home.addEventListener("click", (event) => {
  event.preventDefault();
  selectSection("overview");
});
requestsBack.addEventListener("click", () => selectSection("requests"));
reload.addEventListener("click", () => selectFromHash({saveHistory: false}));
window.addEventListener("hashchange", () => selectFromHash({saveHistory: false}));
document.addEventListener("click", (event) => {
  if (busy && event.target.closest("a:not(.admin-skip)")) event.preventDefault();
}, true);
if (startTelegram()) {
  selectFromHash({saveHistory: false, focus: false});
} else {
  status.textContent = "";
  displayError("Открой админ-панель из бота в Telegram.");
}
