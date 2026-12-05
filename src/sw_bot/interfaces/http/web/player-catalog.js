import {button, field, formatNumber, node} from "./player-ui.js";

const kinds = {
  item: "Снаряжение",
  combat: "Боевые техники",
  social: "Социальные техники",
  clan: "Происхождение",
  element: "Стихии и способности",
};

function options(control, choices) {
  control.replaceChildren(...Object.entries(choices).map(([value, name]) => new Option(name, value)));
}

function renderEntry(entry) {
  const article = node("article", "", "player-reference-entry");
  const title = node("h2", entry.name);
  title.tabIndex = -1;
  article.append(title);
  if (entry.tags.length) article.append(node("p", entry.tags.join(" · "), "player-reference-tags"));
  if (entry.fields.length) {
    const values = node("dl", "", "player-reference-values");
    for (const {label, value, numeric} of entry.fields) {
      const pair = node("div");
      pair.append(node("dt", label), node("dd", numeric ? formatNumber(value) : value));
      values.append(pair);
    }
    article.append(values);
  }
  if (entry.description) article.append(node("p", entry.description, "player-reference-copy"));
  if (entry.bonuses) {
    article.append(node("h3", "Бонусы"), node("p", entry.bonuses, "player-reference-copy"));
  }
  if (entry.hidden_mechanics) {
    article.append(node("h3", "Скрытые механики"), node("p", entry.hidden_mechanics, "player-reference-copy"));
  }
  if (entry.stages.length) {
    article.append(node("h3", "Стадии"));
    for (const stage of entry.stages) {
      const details = node("details", "", "player-reference-stage");
      details.append(node("summary", stage.name), node("p", stage.description, "player-reference-copy"));
      if (stage.conditions.length) {
        const conditions = node("ul");
        conditions.append(...stage.conditions.map((condition) => node("li", condition, "player-reference-copy")));
        details.append(conditions);
      }
      article.append(details);
    }
  }
  return article;
}

export async function mountCatalog(context) {
  const root = node("section", "", "player-reference");
  const categories = node("nav", "", "player-reference-nav");
  categories.setAttribute("aria-label", "Справочники");
  const search = node("input");
  search.type = "search";
  search.placeholder = "Введите название";
  search.maxLength = 100;
  const filter = node("select");
  const sort = node("select");
  options(sort, {asc: "А → Я", desc: "Я → А"});
  const controls = node("div", "", "player-reference-controls");
  controls.append(field("Поиск по названию", search), field("Категория", filter), field("Сортировка", sort));

  const layout = node("div", "", "player-reference-layout");
  const browse = node("div", "", "player-reference-browse");
  const list = node("ul", "", "player-reference-list");
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  const retry = button("Повторить поиск");
  retry.hidden = true;
  const pager = node("div", "", "player-reference-pager");
  const previous = button("Назад");
  const next = button("Вперёд");
  pager.append(previous, next);
  browse.append(status, list, retry, pager);

  const detail = node("div", "", "player-reference-detail");
  const back = button("К списку");
  back.className = "player-reference-back";
  back.hidden = true;
  const reading = node("div");
  detail.append(back, reading);
  layout.append(browse, detail);
  root.append(categories, controls, layout);
  context.content.append(root);

  let kind = "item";
  let offset = 0;
  let previousOffset = null;
  let nextOffset = null;
  let selected = null;
  let timer;
  let listVersion = 0;
  let detailVersion = 0;
  context.onCleanup(() => clearTimeout(timer));

  function closeEntry(restore = false) {
    detailVersion++;
    root.classList.remove("is-reading");
    back.hidden = true;
    selected?.removeAttribute("aria-current");
    if (restore) (selected || search).focus();
    selected = null;
    reading.replaceChildren(node("p", "Выберите запись из списка.", "player-notice"));
  }

  async function openEntry(entry, control) {
    const version = ++detailVersion;
    selected?.removeAttribute("aria-current");
    selected = control;
    selected.setAttribute("aria-current", "true");
    root.classList.add("is-reading");
    back.hidden = false;
    const pending = node("p", "Загружаем запись…", "player-notice");
    pending.setAttribute("role", "status");
    reading.replaceChildren(pending);
    try {
      const data = await context.json(`/reference/${kind}/${entry.id}`);
      if (!context.active() || version !== detailVersion) return;
      const article = renderEntry(data);
      reading.replaceChildren(article);
      article.firstChild.focus();
    } catch (failure) {
      if (!context.active() || version !== detailVersion || context.handleAuth(failure)) return;
      const error = node("p", failure.message || "Запись недоступна.", "player-notice");
      error.setAttribute("role", "alert");
      reading.replaceChildren(error);
    }
  }

  async function load() {
    const version = ++listVersion;
    closeEntry();
    list.replaceChildren();
    list.setAttribute("aria-busy", "true");
    retry.hidden = true;
    pager.hidden = true;
    status.textContent = "Загружаем записи…";
    const params = new URLSearchParams({q: search.value, offset, sort: sort.value});
    const category = filter.value;
    if (category) params.set("category", category);
    try {
      const data = await context.json(`/reference/${kind}?${params}`);
      if (!context.active() || version !== listVersion) return;
      options(filter, {"": "Все категории", ...data.categories});
      filter.value = category;
      previousOffset = data.previous_offset;
      nextOffset = data.next_offset;
      previous.disabled = previousOffset === null;
      next.disabled = nextOffset === null;
      pager.hidden = previous.disabled && next.disabled;
      status.textContent = data.entries.length ? "" : "По этим условиям ничего не найдено.";
      for (const entry of data.entries) {
        const row = node("li");
        const control = button("", "player-reference-row");
        control.append(node("strong", entry.name));
        if (entry.tags.length) control.append(node("small", entry.tags.join(" · ")));
        control.addEventListener("click", () => openEntry(entry, control));
        row.append(control);
        list.append(row);
      }
    } catch (failure) {
      if (!context.active() || version !== listVersion || context.handleAuth(failure)) return;
      status.textContent = failure.message;
      retry.hidden = false;
    } finally {
      if (context.active() && version === listVersion) list.setAttribute("aria-busy", "false");
    }
  }

  function reset() {
    clearTimeout(timer);
    offset = 0;
    load();
  }

  for (const [value, label] of Object.entries(kinds)) {
    const entry = button(label);
    entry.setAttribute("aria-pressed", String(value === kind));
    entry.addEventListener("click", () => {
      if (kind === value) return;
      categories.querySelector('[aria-pressed="true"]').setAttribute("aria-pressed", "false");
      entry.setAttribute("aria-pressed", "true");
      kind = value;
      search.value = "";
      options(filter, {"": "Все категории"});
      reset();
    });
    categories.append(entry);
  }
  search.addEventListener("input", () => {
    listVersion++;
    clearTimeout(timer);
    timer = setTimeout(reset, 240);
  });
  filter.addEventListener("change", reset);
  sort.addEventListener("change", reset);
  back.addEventListener("click", () => closeEntry(true));
  previous.addEventListener("click", () => {
    if (previousOffset === null) return;
    clearTimeout(timer);
    offset = previousOffset;
    load();
  });
  next.addEventListener("click", () => {
    if (nextOffset === null) return;
    clearTimeout(timer);
    offset = nextOffset;
    load();
  });
  retry.addEventListener("click", load);
  options(filter, {"": "Все категории"});
  await load();
}
