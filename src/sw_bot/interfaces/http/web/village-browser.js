import {button, dateLabel, empty, node, routeLink, villageScene} from "./player-ui.js";
import {legacyVillagePlacement, renderLocation, villageMapUrl} from "./village-map-location.js";

const sectionNames = {
  shinobi: "Шиноби", buildings: "Сооружения", documents: "Документы",
  teams: "Команды", organizations: "Организации", missions: "Миссии",
  treasury: "Казна", awareness: "Осведомлённость",
};
const typeNames = {
  defensive: "Оборонительное", operational: "Оперативное", industrial: "Промышленное",
  entertainment: "Развлекательное", special: "Особое", farm: "Ферма", mine: "Шахта", complex: "Комплекс",
};
const numeric = new Intl.NumberFormat("ru", {maximumFractionDigits: 1});
const ryo = (value) => value == null ? "Не подтверждена" : numeric.format(value) + " рё";
const savedBuildingFilters = new Map();

/** Add the selected player or administrator visibility mode to a village request. */
export function withVillageView(path, view) {
  if (!view) return path;
  return path + (path.includes("?") ? "&" : "?") + "view=" + view;
}

/** Display the authorized links for switching between village visibility modes. */
export function villageViewSwitch(view, link) {
  const views = node("nav", "", "village-view-switch");
  views.setAttribute("aria-label", "Режим просмотра");
  for (const [mode, title] of [["player", "Вид игрока"], ["admin", "Вид админа"]]) {
    const option = link(title, mode);
    if (mode === view) option.setAttribute("aria-current", "true");
    views.append(option);
  }
  return views;
}

function administrativeLink(text, path) {
  const link = node("a", text, "village-action");
  link.href = "/app/admin#" + path;
  return link;
}

function sectionOverview(village) {
  const hero = node("section", "", "village-hero");
  const scene = villageScene(village.name);
  if (scene) hero.dataset.scene = scene;
  const name = node("div", "", "village-hero-name");
  name.append(node("h2", village.full_name || village.name));
  if (village.leader_name) name.append(node("p", "Глава деревни · " + village.leader_name));
  hero.append(name);
  const stats = node("dl", "", "village-facts");
  const shinobi = numeric.format(village.active_characters) +
    (village.shinobi_capacity == null ? "" : " / " + numeric.format(village.shinobi_capacity));
  for (const [label, value] of [
    ["Шиноби", shinobi], ["Команды", village.team_count],
    ["Казна", village.budget_enabled ? ryo(village.budget_ryo) : null],
    ["Фермы", village.farm_count], ["Шахты", village.mine_count],
  ]) {
    if (value == null) continue;
    const stat = node("div");
    stat.append(node("dt", label), node("dd", String(value)));
    stats.append(stat);
  }
  return [hero, stats];
}

function recordCard(item, type, loadDetail) {
  const card = node("details", "", "village-record");
  if (item.building_type_code) card.dataset.category = item.building_type_code;
  const summary = node("summary");
  const heading = node("span", "", "village-record-heading");
  if (type) heading.append(node("span", type, "village-record-category"));
  heading.append(node("strong", item.name));
  if (item.map_x != null) heading.append(node("small", "Координаты · " + item.map_x + ", " + item.map_y));
  summary.append(heading);
  const body = node("div", "", "village-record-body");
  body.setAttribute("aria-live", "polite");
  let requested = false;
  card.append(summary, body);
  card.addEventListener("toggle", async () => {
    if (!card.open || requested) return;
    requested = true;
    body.textContent = "Загружаем…";
    try {
      const detail = await loadDetail(item.id);
      if (!card.isConnected) return;
      body.replaceChildren();
      if (detail.body) body.append(node("p", detail.body));
      if (detail.effect) {
        body.append(node("h4", "Эффект"), node("p", detail.effect));
      }
      if (detail.members.length) {
        const roster = node("ul");
        for (const member of detail.members) {
          roster.append(node("li", member.name + (member.role ? " · " + member.role : "")));
        }
        body.append(node("h4", "Состав"), roster);
      }
      if (!body.childElementCount) body.append(node("p", "Описание пока отсутствует."));
    } catch (failure) {
      body.textContent = failure.message;
      requested = false;
    }
  });
  return card;
}

function buildingLink(item, buildingRoute) {
  const link = routeLink("", buildingRoute(item.id), "village-record village-building-link");
  if (item.building_type_code) link.dataset.category = item.building_type_code;
  const heading = node("span", "", "village-record-heading");
  const category = item.building_type_name || typeNames[item.building_type_code];
  if (category) heading.append(node("span", category, "village-record-category"));
  heading.append(node("strong", item.name));
  if (item.map_x != null && item.map_y != null) {
    heading.append(node("small", `${numeric.format(item.map_x)} / ${numeric.format(item.map_y)}`));
  }
  link.append(heading, node("span", "→", "village-building-link-arrow"));
  link.lastElementChild.setAttribute("aria-hidden", "true");
  return link;
}

function directory(root, request, renderItems, filters = () => ({}), onPage = () => {}) {
  const results = node("div");
  const status = node("p", "", "village-feedback");
  status.setAttribute("role", "status");
  const more = button("Показать ещё", "village-action");
  more.hidden = true;
  root.append(status, results, more);
  let cursor = null;
  let generation = 0;

  async function load(append = false) {
    const version = ++generation;
    more.disabled = true;
    if (!append) {
      cursor = null;
      more.hidden = true;
      results.replaceChildren();
    }
    const query = new URLSearchParams(filters());
    if (append) query.set("cursor", String(cursor));
    status.textContent = "Загружаем…";
    root.setAttribute("aria-busy", "true");
    try {
      const parameters = query.toString();
      const data = await request(parameters ? "?" + parameters : "");
      if (version !== generation || !root.isConnected) return;
      status.textContent = data.items.length ? "" : "Записей не найдено.";
      onPage(data);
      if (data.items.length) results.append(renderItems(data.items));
      cursor = data.next_cursor;
      more.hidden = cursor == null;
    } catch (failure) {
      if (version === generation && root.isConnected) status.textContent = failure.message;
    } finally {
      if (version === generation) {
        root.removeAttribute("aria-busy");
        more.disabled = false;
      }
    }
  }
  more.addEventListener("click", () => load(true));
  load();
  return load;
}

/** Mount the building directory with persistent filters and routes to its articles. */
export function mountBuildings(root, request, {publicOnly, buildingRoute, directoryKey, showTitle = true}) {
  const form = node("form", "", "village-directory-filters");
  const searchLabel = node("label", "Название");
  const search = node("input");
  search.type = "search";
  search.placeholder = "Найти здание";
  search.maxLength = 100;
  searchLabel.append(search);
  const categoryLabel = node("label", "Категория");
  const category = node("select");
  category.append(new Option("Все категории", ""));
  categoryLabel.append(category);
  categoryLabel.hidden = true;
  const submit = button("Найти", "village-action village-action-primary");
  submit.type = "submit";
  form.append(searchLabel, categoryLabel, submit);
  if (showTitle) root.append(node("h3", publicOnly ? "Развлекательные здания" : "Сооружения"));
  root.append(form);
  let applied = savedBuildingFilters.get(directoryKey) || {};
  search.value = applied.q || "";
  const load = directory(root, request, (items) => {
    const grid = node("div", "", "village-building-grid");
    for (const item of items) {
      grid.append(buildingLink(item, buildingRoute));
    }
    return grid;
  }, () => applied, ({categories}) => {
    if (!categories || publicOnly) return;
    const selected = applied.category;
    category.replaceChildren(new Option("Все категории", ""), ...categories.map((item) => new Option(item.name, item.id)));
    if (categories.some((item) => item.id === selected)) category.value = selected;
    categoryLabel.hidden = categories.length <= 1;
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    applied = {};
    if (search.value.trim()) applied.q = search.value.trim();
    if (category.value) applied.category = category.value;
    savedBuildingFilters.set(directoryKey, applied);
    load();
  });
}

function articleSection(title, body) {
  const section = node("section", "", "village-wiki-section");
  section.append(node("h3", title));
  for (const paragraph of body.trim().split(/\n\s*\n/)) section.append(node("p", paragraph));
  return section;
}

function wikiGallery(story, photos, loadImage) {
  const gallery = node("section", "", "village-wiki-gallery");
  gallery.setAttribute("aria-label", "Галерея сооружения");
  const stage = node("div", "", "village-wiki-cover");
  const expand = button("", "village-wiki-picture");
  expand.setAttribute("aria-label", "Увеличить изображение");
  const image = node("img");
  const zoomLabel = node("span", "Увеличить", "village-wiki-zoom-label");
  zoomLabel.setAttribute("aria-hidden", "true");
  expand.append(image, zoomLabel);
  const status = node("p", "", "village-wiki-picture-status");
  status.setAttribute("role", "status");
  const retry = button("Попробовать ещё раз", "village-action");
  stage.append(expand, status, retry);
  const thumbnails = node("div", "", "village-wiki-thumbnails");
  thumbnails.setAttribute("role", "group");
  thumbnails.setAttribute("aria-label", "Выбор изображения");
  const dialog = node("dialog", "", "village-wiki-dialog");
  const preview = node("img");
  const dialogTop = node("div", "", "village-wiki-dialog-bar");
  const close = button("Закрыть", "village-action");
  close.autofocus = true;
  close.addEventListener("click", () => dialog.close());
  dialog.setAttribute("aria-label", "Просмотр изображения");
  const dialogStatus = node("p", "", "village-wiki-picture-status");
  dialogStatus.setAttribute("role", "status");
  const dialogRetry = button("Повторить загрузку", "village-action village-wiki-dialog-retry");
  dialogRetry.hidden = true;
  const controls = [];
  const source = new Map();
  let active = 0;
  let generation = 0;
  const ordered = [...photos].sort((a, b) => Number(b.main) - Number(a.main));

  function getImage(photo) {
    if (!source.has(photo.url)) {
      source.set(photo.url, loadImage(photo.url).catch((failure) => {
        source.delete(photo.url);
        throw failure;
      }));
    }
    return source.get(photo.url);
  }

  function navigation() {
    const area = node("div", "", "village-wiki-picture-controls");
    const previous = button("‹", "village-action");
    previous.setAttribute("aria-label", "Предыдущее изображение");
    previous.addEventListener("click", () => select(active - 1));
    const count = node("span");
    count.setAttribute("aria-live", "polite");
    controls.push(count);
    const next = button("›", "village-action");
    next.setAttribute("aria-label", "Следующее изображение");
    next.addEventListener("click", () => select(active + 1));
    area.append(previous, count, next);
    return area;
  }

  async function select(index, scroll = true) {
    active = (index + ordered.length) % ordered.length;
    const version = ++generation;
    const photo = ordered[active];
    gallery.dataset.active = String(active + 1);
    status.textContent = dialogStatus.textContent = "Загружаем изображение…";
    expand.hidden = preview.hidden = retry.hidden = dialogRetry.hidden = true;
    for (const count of controls) count.textContent = `${active + 1} / ${ordered.length}`;
    for (const [position, thumbnail] of [...thumbnails.children].entries()) {
      thumbnail.setAttribute("aria-pressed", String(position === active));
    }
    const selected = thumbnails.children[active];
    if (scroll && selected) {
      const bounds = thumbnails.getBoundingClientRect();
      const item = selected.getBoundingClientRect();
      if (thumbnails.scrollWidth > thumbnails.clientWidth) {
        thumbnails.scrollLeft += item.left - bounds.left - (bounds.width - item.width) / 2;
      }
      if (thumbnails.scrollHeight > thumbnails.clientHeight) {
        thumbnails.scrollTop += item.top - bounds.top - (bounds.height - item.height) / 2;
      }
    }
    try {
      const url = await getImage(photo);
      if (!url || generation !== version || !gallery.isConnected) return;
      image.src = preview.src = url;
      image.alt = preview.alt = photo.name;
      expand.hidden = preview.hidden = false;
      status.textContent = dialogStatus.textContent = "";
    } catch {
      if (generation !== version || !gallery.isConnected) return;
      status.textContent = dialogStatus.textContent = "Не удалось загрузить изображение. Попробуй ещё раз.";
      retry.hidden = dialogRetry.hidden = false;
    }
  }

  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const thumbnail = entry.target;
      observer.unobserve(thumbnail);
      const photo = ordered[Number(thumbnail.dataset.index)];
      getImage(photo).then((url) => {
        if (url && thumbnail.isConnected) thumbnail.querySelector("img").src = url;
      }).catch(() => {
        if (thumbnail.isConnected) thumbnail.querySelector("img").removeAttribute("src");
      });
    }
  }, {rootMargin: "120px"});

  gallery.append(stage);
  retry.addEventListener("click", () => select(active, false));
  dialogRetry.addEventListener("click", () => {
    close.focus();
    select(active, false);
  });
  expand.addEventListener("click", () => dialog.showModal());
  if (ordered.length > 1) {
    gallery.classList.add("village-wiki-gallery-multiple");
    gallery.append(navigation(), thumbnails);
    dialogTop.append(navigation());
    for (const [index, photo] of ordered.entries()) {
      const thumbnail = button("", "village-wiki-thumbnail");
      thumbnail.dataset.index = String(index);
      thumbnail.setAttribute("aria-label", `Изображение ${index + 1}: ${photo.name}`);
      thumbnail.append(node("img"));
      thumbnail.querySelector("img").alt = "";
      thumbnail.addEventListener("click", () => select(index));
      thumbnails.append(thumbnail);
      observer.observe(thumbnail);
    }
    dialog.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
      event.preventDefault();
      select(active + (event.key === "ArrowLeft" ? -1 : 1));
    });
  }
  dialogTop.append(close);
  dialog.append(dialogTop, preview, dialogStatus, dialogRetry);
  gallery.append(dialog);
  story.prepend(gallery);
  select(0, false);
  return () => observer.disconnect();
}

/** Show a building's description, gallery and map location using the caller's access scope. */
export function renderBuildingArticle(root, building, {loadImage, manage, onCleanup, villageId, from = "admin"} = {}) {
  const article = node("article", "", "village-wiki");
  const header = node("header", "", "village-wiki-header");
  const heading = node("div", "", "village-wiki-heading");
  heading.append(node("h2", building.name));
  header.append(heading);
  if (manage && building.administrative) header.append(manage());
  article.append(header);
  const story = node("div", "", "village-wiki-story");
  const body = node("div", "", "village-wiki-body");
  const description = node("div", "", "village-wiki-copy");
  description.append(articleSection("Описание", building.body || "Описание пока не добавлено."));
  if (building.effect) description.append(articleSection("Эффект", building.effect));
  const details = node("aside", "", "village-wiki-details");
  details.setAttribute("aria-label", "Сведения о сооружении");
  const facts = node("dl", "", "village-wiki-facts");
  for (const [label, value] of [["Деревня", building.village_name], ["Категория", building.building_type_name]]) {
    if (value) {
      const row = node("div");
      row.append(node("dt", label), node("dd", value));
      facts.append(row);
    }
  }
  if (facts.childElementCount) details.append(facts);
  if (building.members?.length) {
    const section = node("section", "", "village-wiki-section");
    const roster = node("ul");
    for (const member of building.members) {
      const row = node("li", member.name);
      if (member.role) row.append(node("small", member.role));
      roster.append(row);
    }
    section.append(node("h3", "Состав"), roster);
    details.append(section);
  }
  const placement = building.map_placement ?? legacyVillagePlacement(building.map_x, building.map_y);
  if (villageId && placement) {
    const location = node("section", "", "village-wiki-location village-wiki-section");
    location.append(node("h3", "Расположение"));
    details.append(location);
    void renderLocation(location, {villageId, placement, from});
  }
  body.append(description);
  if (details.childElementCount) body.append(details);
  else body.classList.add("village-wiki-body-simple");
  story.append(body);
  article.append(story);
  if (building.images?.length) {
    const disconnect = wikiGallery(story, building.images, loadImage);
    onCleanup?.(disconnect);
  }
  root.append(article);
}

function rosterName(item) {
  if (item.can_open_dossier) return administrativeLink(item.name, "characters/" + item.id + "/overview");
  const url = item.profile_url || "";
  if (/^(https:\/\/t\.me\/[A-Za-z0-9_]+|tg:\/\/user\?id=\d+)$/.test(url)) {
    const link = node("a", item.name);
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }
  return node("span", item.name);
}

function tablePage(entries, labels, values) {
  const table = node("table", "", "village-table");
  const heading = table.createTHead().insertRow();
  for (const title of labels) {
    const th = node("th", title);
    th.scope = "col";
    heading.append(th);
  }
  const body = table.createTBody();
  for (const item of entries) {
    const row = body.insertRow();
    for (const value of values(item)) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? "—";
    }
  }
  return table;
}

function renderSection(root, request, section, {village, view, buildingRoute}) {
  if (section === "buildings") {
    mountBuildings(root, (suffix) => request(section + suffix), {
      publicOnly: !village.administrative, buildingRoute, directoryKey: village.id + ":" + view,
    });
    return;
  }
  root.append(node("h3", sectionNames[section]));
  const balance = node("p", "", "village-feedback");
  if (section === "treasury") root.append(balance);
  const tables = {
    shinobi: [["Персонаж", "Ранг"], (item) => [rosterName(item), item.rank_name]],
    missions: [["Ранг", "Успешно", "Неудачно"], (item) => [item.mission_rank, item.success_count, item.failure_count]],
    awareness: [["Деревня", "Уровень"], (item) => [item.name, item.value + " / 10"]],
    treasury: [["Операция", "Дата", "Изменение", "Остаток"], (item) => [
      item.name, dateLabel(item.created_at), ryo(item.amount_ryo), ryo(item.balance_after_ryo),
    ]],
  };
  directory(root, (suffix) => request(section + suffix), (items) => {
    if (tables[section]) return tablePage(items, ...tables[section]);
    const grid = node("div", "", "village-building-grid");
    for (const item of items) {
      grid.append(recordCard(item, typeNames[item.building_type_code], (id) => request(section + "/" + id)));
    }
    return grid;
  }, () => ({}), (data) => {
    if (section === "treasury") balance.textContent = "На счету · " + ryo(data.budget_ryo);
  });
}

/** Load the player's village and open the directory or building specified by the route. */
export async function mountVillage(context) {
  const {village, sections, world_map_url: atlas} = await context.json(withVillageView("/village/workspace", context.route.villageView));
  if (!context.active()) return;
  if (!village) {
    empty(context.content, "У активного персонажа пока нет деревни.");
    context.actions.append(routeLink("Открыть досье", "dossier", "player-button"));
    return;
  }
  const view = village.administrative ? "admin" : "player";
  const buildingRoute = (id, mode = view) => `village/buildings/${mode}/${id}`;
  const request = (suffix) => context.json(withVillageView("/village/sections/" + suffix, view));
  if (context.route.villageBuilding) {
    const id = context.route.villageBuilding;
    context.setTitle("Сооружение");
    context.actions.append(routeLink("К сооружениям", "village/buildings/" + view, "village-action"));
    if (village.can_admin) context.actions.append(villageViewSwitch(view, (title, mode) => routeLink(title, buildingRoute(id, mode))));
    try {
      const building = await request("buildings/" + id);
      if (!context.active()) return;
      renderBuildingArticle(context.content, building, {
        villageId: village.id, from: "player",
        loadImage: context.privateImage, onCleanup: context.onCleanup,
        manage: () => {
          const link = administrativeLink("Редактировать", `villages/${village.id}/manage/buildings/${id}`);
          link.className = "village-wiki-edit";
          return link;
        },
      });
    } catch (failure) {
      if (!context.active()) return;
      if (view === "player" && [403, 404].includes(failure.status)) {
        empty(context.content, "Это сооружение не отображается для игроков.");
        return;
      }
      throw failure;
    }
    return;
  }
  const page = node("div", "", "village-page");
  page.append(...sectionOverview(village));
  if (village.description) page.append(node("p", village.description, "village-description"));
  if (village.administrative) {
    context.actions.append(administrativeLink("Управление деревней", "villages/" + village.id));
  }
  if (atlas) {
    const map = node("a", "Карта", "village-action");
    map.href = villageMapUrl(village.id, "player");
    context.actions.append(map);
  }
  const viewArea = node("div");
  if (village.can_admin) context.actions.prepend(viewArea);
  const tabs = node("nav", "", "village-tabs");
  tabs.setAttribute("aria-label", "Разделы деревни");
  const region = node("section", "", "village-directory");
  const activate = (key, tab) => {
    for (const item of tabs.children) item.removeAttribute("aria-current");
    tab.setAttribute("aria-current", "true");
    const panel = node("div");
    region.replaceChildren(panel);
    if (village.can_admin) viewArea.replaceChildren(villageViewSwitch(view, (title, mode) => routeLink(title, `village/${key}/${mode}`)));
    renderSection(panel, request, key, {village, view, buildingRoute});
  };
  const visibleSections = sections.filter((key) => key !== "map");
  for (const key of visibleSections) {
    const label = key === "buildings" && !village.administrative ? "Развлекательные здания" : sectionNames[key];
    const tab = button(label);
    tab.dataset.section = key;
    tab.addEventListener("click", () => activate(key, tab));
    tabs.append(tab);
  }
  page.append(tabs, region);
  context.content.append(page);
  const selected = visibleSections.includes(context.route.villageSection) ? context.route.villageSection : visibleSections[0];
  if (selected) activate(selected, Array.from(tabs.children).find((tab) => tab.dataset.section === selected));
}
