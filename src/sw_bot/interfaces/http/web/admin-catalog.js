import {apiRequest, startTelegram} from "./telegram.js";
import {confirmDraftDiscard} from "./app-confirmation.js";
import {guardDraftNavigation} from "./draft-navigation.js";
import {featureCatalog} from "./admin-feature-catalog.js";
import {formatNumber} from "./player-ui.js";

const $ = (id) => document.getElementById(id);
const root = "/app/admin/catalog";
const state = {
  kind: "item", specs: [], presets: [], preset: "", entry: null, query: "", offset: 0, pageSize: 12,
  sort: "default", filters: {}, loadingList: false,
  more: false, busy: false, reviewed: null, conflict: false,
  edits: new Map(), profiles: new Map(), referenceLabels: new Map(),
};
const kindButtons = [...document.querySelectorAll("[data-kind]")];
const profileEnabled = (group) => state.profiles.get(group) ?? Boolean(state.entry?.values[group]);
let listRequest = null;
let searchTimer = null;
const features = featureCatalog({showDetail});

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action, className) {
  const node = element("button", text, className);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function status(id, message = "", error = false) {
  const node = $(id);
  node.textContent = message;
  node.hidden = !message;
  node.classList.toggle("catalog-error", error);
}

async function json(path, payload, signal) {
  const options = payload === undefined ? {signal} : {signal, method: "POST", body: JSON.stringify(payload)};
  return (await apiRequest(root + path, options)).json();
}

function getValue(path) {
  const [group, field] = path.split(".");
  return state.entry?.values[group]?.[field];
}

const fieldValue = (path) => state.edits.has(path) ? state.edits.get(path) : getValue(path);

function patchValues() {
  const values = {};
  for (const [group, enabled] of state.profiles) values[group] = enabled ? {} : null;
  for (const [path, value] of state.edits) {
    const [group, field] = path.split(".");
    if (group === "fields" || profileEnabled(group)) {
      (values[group] ??= {})[field] = value;
    }
  }
  return values;
}

const dirty = () => state.kind === "features" ? features.isDirty()
  : Boolean(state.entry?.copy_from || state.confirmAccess) || Object.keys(patchValues()).length > 0;

function setField(spec, value) {
  if (value === undefined || JSON.stringify(getValue(spec.path)) === JSON.stringify(value)) {
    state.edits.delete(spec.path);
  } else {
    state.edits.set(spec.path, value);
  }
  changed();
}

function changeProfile(group, enabled) {
  if (enabled === Boolean(state.entry.values[group])) state.profiles.delete(group);
  else state.profiles.set(group, enabled);
  changed();
}

function changed() {
  state.confirmAccess = false;
  state.reviewed = null;
  $("review").hidden = true;
  if (!state.conflict) status("editor-status");
  updateControls();
}

function updateControls() {
  $("new-entry").disabled = state.busy;
  $("return-to-list").disabled = state.busy;
  $("previous-page").disabled = state.busy || state.loadingList || state.offset === 0;
  $("next-page").disabled = state.busy || state.loadingList || !state.more;
  $("clear-query").disabled = !$("catalog-query").value;
  $("clear-filters").hidden = !Object.keys(state.filters).length;
  $("preview-entry").disabled = state.busy || state.conflict
    || Boolean(state.entry?.entry_id && !state.entry.access_pending && !dirty());
  $("save-entry").disabled = state.busy || !state.reviewed;
  $("reload-entry").disabled = state.busy;
  $("copy-entry").disabled = state.busy;
  $("delete-entry").disabled = state.busy || state.conflict;
  $("catalog-preset").disabled = state.busy;
  $("catalog-fields").inert = state.busy;
  const access = $("catalog-access-confirm");
  if (access) access.disabled = state.busy;
  $("catalog-form").setAttribute("aria-busy", String(state.busy));
}

async function interact(action) {
  if (state.busy) return;
  state.busy = true;
  updateControls();
  try {
    await action();
  } catch (error) {
    if (error.status === 409 && state.entry?.entry_id) {
      state.conflict = true;
      $("reload-entry").hidden = false;
    }
    state.reviewed = null;
    status("editor-status", error.message, true);
  } finally {
    state.busy = false;
    updateControls();
  }
}

/** Keep the current form intact unless the user approves replacing its draft. */
const discardDraft = () => !dirty() || confirmDraftDiscard();

async function loadKind(kind) {
  cancelList();
  if (kind === "features") {
    state.kind = kind;
    $("definition-workspace").hidden = true;
    $("feature-workspace").hidden = false;
    for (const tab of kindButtons) tab.setAttribute("aria-pressed", String(tab.dataset.kind === kind));
    await features.activate();
    return;
  }
  const schema = await json(`/${kind}/fields`);
  if (state.kind === "features") features.deactivate();
  $("definition-workspace").hidden = false;
  $("feature-workspace").hidden = true;
  Object.assign(state, {kind, specs: schema.fields, presets: schema.presets ?? [], query: "", offset: 0, more: false, filters: {}});
  $("catalog-query").value = "";
  $("catalog-preset").replaceChildren(new Option("Пустая форма", ""),
    ...state.presets.map(({id, label}) => new Option(label, id)));
  renderListControls(schema.listing);
  for (const tab of kindButtons) {
    const active = tab.dataset.kind === kind;
    tab.setAttribute("aria-pressed", String(active));
    if (active) $("kind-title").textContent = tab.textContent;
  }
  selectEntry(null);
  await loadEntries();
}

function renderListControls(listing) {
  const sort = $("catalog-sort");
  sort.replaceChildren(...listing.sorts.map(({value, label}) => new Option(label, value)));
  state.sort = sort.value;
  const filters = $("catalog-filters");
  filters.replaceChildren();
  for (const {key, label, choices} of listing.filters) {
    const select = element("select");
    select.dataset.filter = key;
    select.dataset.default = key === "activity" ? "active" : "";
    if (key !== "activity") select.append(new Option("Все значения", ""));
    select.append(...choices.map(({value, label: title}) => new Option(title, value)));
    select.value = select.dataset.default;
    select.addEventListener("change", () => {
      if (select.value === select.dataset.default) delete state.filters[key];
      else state.filters[key] = select.value;
      state.offset = 0;
      loadEntries();
    });
    const field = element("label", undefined, "field");
    field.append(element("span", label), select);
    filters.append(field);
  }
}

function setListLoading(loading) {
  state.loadingList = loading;
  $("entries").inert = loading;
  $("entries").setAttribute("aria-busy", String(loading));
  updateControls();
}

function cancelList() {
  clearTimeout(searchTimer);
  listRequest?.abort();
  listRequest = null;
  setListLoading(false);
}

function listRow(row, specs) {
  const item = element("li");
  const open = button("", () => openEntry(row.entry_id), "catalog-record");
  open.append(element("span", row.name, "catalog-record-name"));
  const metadata = [];
  for (const [field, value] of Object.entries(row.attributes)) {
    if (field === "is_active") {
      if (!value) metadata.push("Неактивная запись");
    } else if (value !== null) {
      const spec = specs.get(`fields.${field}`);
      const label = displayValue(spec, value);
      metadata.push(field === "rank" ? `Ранг ${label}` : label);
    }
  }
  if (metadata.length) open.append(element("span", metadata.join(" · "), "catalog-record-meta"));
  open.dataset.entry = row.entry_id;
  item.append(open);
  return item;
}

async function loadEntries() {
  cancelList();
  const controller = new AbortController();
  listRequest = controller;
  const current = () => controller === listRequest && !controller.signal.aborted;
  const list = $("entries");
  setListLoading(true);
  $("list-retry").hidden = true;
  status("list-status", "Загружаем записи…");
  const params = new URLSearchParams({query: state.query, offset: state.offset, sort: state.sort, ...state.filters});
  try {
    const page = await json(`/${state.kind}/entries?${params}`, undefined, controller.signal);
    if (!current()) return;
    Object.assign(state, {pageSize: page.page_size, more: page.has_more});
    if (!page.entries.length && state.offset) {
      state.offset = 0;
      return loadEntries();
    }
    const filtered = state.query || Object.keys(state.filters).length;
    status("list-status", page.entries.length ? "" : filtered
      ? "Совпадений нет. Измените поиск или фильтры."
      : "В справочнике пока нет записей.");
    const specs = new Map(state.specs.map((spec) => [spec.path, spec]));
    list.replaceChildren(...page.entries.map((row) => listRow(row, specs)));
    list.scrollTop = 0;
    markSelected();
    $("pagination").hidden = state.offset === 0 && !state.more;
    $("page-number").textContent = `Стр. ${Math.floor(state.offset / state.pageSize) + 1}`;
  } catch (error) {
    if (!current()) return;
    list.replaceChildren();
    $("pagination").hidden = true;
    $("list-retry").hidden = false;
    status("list-status", error.message, true);
  } finally {
    if (current()) {
      listRequest = null;
      setListLoading(false);
    }
  }
}

function searchEntries(delay = 0) {
  state.query = $("catalog-query").value.trim();
  state.offset = 0;
  cancelList();
  if (delay) {
    setListLoading(true);
    searchTimer = setTimeout(loadEntries, delay);
  } else {
    loadEntries();
  }
}

function markSelected() {
  for (const item of $("entries").querySelectorAll("button")) {
    item.setAttribute("aria-pressed", String(item.dataset.entry === state.entry?.entry_id));
  }
}

function openEntry(id, refresh = false) {
  return interact(async () => {
    if (!refresh && id === state.entry?.entry_id) {
      showDetail(true);
      return;
    }
    if (!await discardDraft()) return;
    const row = await json(`/${state.kind}/entries/${id}`);
    selectEntry(row, true);
  });
}

function showDetail(detail, focus = true) {
  $("catalog").dataset.detail = String(detail);
  if (focus) $(detail ? "entry-title" : "catalog-list").focus();
}

function selectEntry(row, focus = false) {
  Object.assign(state, {entry: row, conflict: false, reviewed: null, confirmAccess: false, preset: "", edits: new Map(), profiles: new Map()});
  state.referenceLabels = new Map(Object.entries(row?.reference_labels ?? {}).map(([path, label]) => [
    path, label && typeof label === "object" ? new Map(Object.entries(label)) : new Map([[getValue(path), label]]),
  ]));
  const title = $("entry-title");
  title.textContent = row?.name ?? (row ? "Новая запись" : "Выберите запись");
  $("entry-usage").hidden = !row?.entry_id;
  $("entry-usage").textContent = row?.entry_id ? `Ссылок на запись · ${row.usage_count}` : "";
  $("reload-entry").hidden = true;
  $("copy-entry").hidden = !row?.entry_id || !["item", "combat"].includes(state.kind);
  $("delete-entry").hidden = !row?.entry_id;
  $("catalog-preset").value = "";
  $("catalog-preset-field").hidden = !row || Boolean(row.entry_id || row.copy_from) || !state.presets.length;
  $("review").hidden = true;
  $("editor-empty").hidden = Boolean(row);
  $("catalog-form").hidden = !row;
  status("editor-status");
  markSelected();
  if (row) renderFields();
  if (row?.legacy_capacity) {
    status("editor-status", "У этого контейнера старые правила вместимости. Укажите предел веса, чтобы перейти на новые.");
  } else if (row?.access_pending) {
    status("editor-status", "Техника скрыта от игроков до проверки условий изучения. Проверьте их в предпросмотре.");
  }
  showDetail(Boolean(row), focus);
  updateControls();
}

function renderFields() {
  const groups = new Map();
  for (const spec of state.specs) {
    if (spec.path === "fields.code") continue;
    if (!groups.has(spec.group)) groups.set(spec.group, []);
    groups.get(spec.group).push(spec);
  }
  const fields = $("catalog-fields");
  fields.replaceChildren();
  for (const [label, specs] of groups) {
    const group = specs[0].path.split(".")[0];
    const section = element("details", undefined, "catalog-group");
    section.open = group === "fields" || Boolean(state.preset && profileEnabled(group));
    section.append(element("summary", label));
    const grid = element("div", undefined, "catalog-grid");
    if (state.kind === "social" && specs[0].path === "fields.clan_id") grid.classList.add("catalog-access-grid");
    if (group !== "fields") {
      const enabled = element("input");
      enabled.type = "checkbox";
      enabled.checked = profileEnabled(group);
      grid.hidden = !enabled.checked;
      enabled.addEventListener("change", () => {
        grid.hidden = !enabled.checked;
        changeProfile(group, enabled.checked);
      });
      const toggle = element("label", undefined, "catalog-switch");
      toggle.append(enabled, document.createTextNode("Использовать профиль"));
      section.append(toggle);
    }
    for (const spec of specs) {
      const editor = fieldEditor(spec);
      editor.dataset.fieldPath = spec.path;
      if (state.kind === "item" && spec.path === "fields.category") editor.classList.add("catalog-wide");
      grid.append(editor);
    }
    section.append(grid);
    fields.append(section);
  }
  updateActivation();
  updateProfileFields();
}

function updateProfileFields() {
  const showFor = (field, control, value) => {
    const target = document.querySelector(`[data-field-path="${field}"]`);
    if (!target) return;
    target.hidden = fieldValue(control) !== value;
  };
  showFor("container_profile.paper_grade", "container_profile.storage_kind", "sealing");
  showFor("fields.additional_user_ids", "fields.catalog_kind", "unique");
  showFor("puppet_component_profile.agility", "puppet_component_profile.component_kind", "mobility");
  if (state.kind === "element" && !fieldValue("fields.hidden_mechanics")) {
    showFor("fields.hidden_mechanics", "fields.kind", "kekkei_genkai");
  } else {
    const mechanics = document.querySelector('[data-field-path="fields.hidden_mechanics"]');
    if (mechanics) mechanics.hidden = false;
  }
}

function updateActivation() {
  const input = $("catalog-activation");
  if (!input) return;
  const path = "fields.activation_chakra_cost";
  const manual = state.edits.has(path) ? state.edits.get(path) != null : state.entry.automatic_activation === false;
  const rank = fieldValue("fields.rank");
  const spec = state.specs.find((field) => field.path === path);
  input.placeholder = rank ? formatNumber(spec.rank_defaults[rank]) : "";
  if (!manual) input.value = input.placeholder;
}

function fieldEditor(spec) {
  const value = fieldValue(spec.path);
  if (spec.type === "owner_users") return ownerUsersEditor(spec);
  if (spec.type === "equipment_stats") return statEditor(spec, value);
  if (spec.type === "stage_text") return stageEditor(spec, value ?? []);
  if (spec.type === "reference" && spec.reference_kind !== "chakra_control" && !spec.choices.length) {
    return referenceEditor(spec, value);
  }
  const field = element("label", undefined, "field catalog-aligned");
  const caption = element("span", spec.label);
  caption.id = `catalog-label-${spec.path}`;
  const content = element("span", undefined, "catalog-field-control");
  field.append(caption, content);
  if (spec.readonly) {
    content.append(element("output", displayValue(spec, value), "catalog-readonly"));
    content.append(element("small", "Рассчитывается автоматически."));
  } else if (spec.choices.length || ["enum", "boolean", "reference"].includes(spec.type)) {
    const options = spec.type === "boolean" ? [{value: true, label: "Да"}, {value: false, label: "Нет"}] : spec.choices;
    const select = element("select");
    const selectedLabel = spec.type === "reference" ? displayValue(spec, value) : undefined;
    const componentKind = spec.path === "puppet_component_profile.component_kind";
    const placeholder = componentKind ? "Выберите вид"
      : spec.path === "fields.catalog_kind" ? "Выберите доступ"
      : spec.nullable ? "Не указано" : "По умолчанию";
    appendOptions(select, options, value, placeholder, selectedLabel);
    if (componentKind) select.options[0].disabled = true;
    select.addEventListener("change", () => {
      const choice = options.find((option) => String(option.value) === select.value);
      const value = choice ? (["reference", "integer"].includes(spec.type) ? String(choice.value) : choice.value) : spec.nullable ? null : undefined;
      setField(spec, value);
      if (spec.path === "fields.catalog_kind") {
        if (value !== "unique") setField(state.specs.find((field) => field.path === "fields.additional_user_ids"), []);
        updateProfileFields();
      }
      if (spec.path === "fields.rank") updateActivation();
      if (spec.path === "fields.kind" || spec.path.endsWith(".storage_kind") || spec.path.endsWith(".component_kind")) {
        updateProfileFields();
      }
    });
    content.append(select);
  } else if (["integer", "decimal", "text"].includes(spec.type)) {
    const name = spec.path.split(".")[1];
    const multiline = ["description", "bonuses", "hidden_mechanics"].includes(name);
    const input = element(multiline ? "textarea" : "input");
    field.classList.toggle("catalog-wide", multiline);
    if (spec.type === "integer") input.inputMode = "numeric";
    if (spec.type === "decimal") input.inputMode = "decimal";
    if (name === "name") input.required = true;
    if (name === "activation_chakra_cost") {
      input.id = "catalog-activation";
      input.addEventListener("focus", () => input.select());
      input.addEventListener("blur", updateActivation);
    }
    const decimal = spec.type === "decimal";
    const baseline = decimal ? formatNumber(getValue(spec.path)) : "";
    input.value = decimal ? formatNumber(value) : value ?? "";
    input.addEventListener("input", () => {
      const automatic = spec.rank_defaults && state.entry.automatic_activation !== false;
      const unchanged = decimal && !automatic && input.value.replace(",", ".") === baseline.replace(",", ".");
      if ((automatic && input.value === "") || unchanged) {
        setField(spec, undefined);
      } else {
        setField(spec, input.value === ""
          ? (spec.nullable ? null : undefined) : input.value);
      }
    });
    content.append(input);
  } else {
    content.append(element("output", displayValue(spec, value), "catalog-readonly"));
  }
  const control = content.firstElementChild;
  control.setAttribute("aria-labelledby", caption.id);
  if (spec.help) {
    const help = element("small", spec.help);
    help.id = `catalog-help-${spec.path}`;
    content.append(help);
    control.setAttribute("aria-describedby", help.id);
  }
  return field;
}

function appendOptions(select, options, value, placeholder, selectedLabel) {
  select.append(new Option(placeholder, ""));
  for (const option of options) select.append(new Option(option.label, String(option.value)));
  const current = String(value ?? "");
  if (current && ![...select.options].some((option) => option.value === current)) {
    select.append(new Option(selectedLabel ?? current, current));
  }
  select.value = current;
}

function ownerUsersEditor(spec) {
  const block = element("div", undefined, "field catalog-aligned catalog-wide");
  block.setAttribute("role", "group");
  block.setAttribute("aria-label", spec.label);
  const caption = element("span", spec.label);
  const content = element("div", undefined, "catalog-field-control");
  const selected = element("div", undefined, "catalog-reference-results");
  const query = element("input");
  query.type = "search";
  query.maxLength = 256;
  query.placeholder = "Имя персонажа";
  query.setAttribute("aria-label", `Поиск · ${spec.label}`);
  const results = element("div", undefined, "catalog-reference-results");
  const message = element("div");
  message.setAttribute("role", "status");
  const render = () => {
    selected.replaceChildren();
    const ids = fieldValue(spec.path) ?? [];
    for (const id of ids) {
      const label = state.referenceLabels.get(spec.path)?.get(id) ?? `Игрок ${id}`;
      selected.append(button(`Убрать: ${label}`, () => {
        setField(spec, ids.filter((entry) => entry !== id));
        render();
      }));
    }
  };
  const find = button("Найти", async () => {
    if (find.disabled || !query.value.trim()) return;
    find.disabled = true;
    message.textContent = "Ищем…";
    results.replaceChildren();
    try {
      const params = new URLSearchParams({query: query.value});
      const data = await json(`/${state.kind}/references/${spec.path}?${params}`);
      message.textContent = data.entries.length ? "" : "Нет совпадений.";
      for (const entry of data.entries) {
        results.append(button(entry.name, () => {
          const ids = fieldValue(spec.path) ?? [];
          if (!ids.includes(entry.entry_id)) setField(spec, [...ids, entry.entry_id]);
          if (!state.referenceLabels.has(spec.path)) state.referenceLabels.set(spec.path, new Map());
          state.referenceLabels.get(spec.path).set(entry.entry_id, entry.name);
          render();
          results.replaceChildren();
        }));
      }
    } catch (error) {
      message.textContent = error.message;
    } finally {
      find.disabled = false;
    }
  });
  query.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      find.click();
    }
  });
  content.append(selected, query, find, message, results);
  block.append(caption, content);
  render();
  return block;
}

function referenceEditor(spec, value) {
  const block = element("div", undefined, "field catalog-aligned");
  block.setAttribute("role", "group");
  block.setAttribute("aria-label", spec.label);
  const selected = element("output", displayValue(spec, value), "catalog-readonly");
  const lookup = element("details", undefined, "catalog-lookup");
  const actions = element("div", undefined, "catalog-reference");
  const query = element("input");
  query.type = "search";
  query.maxLength = 256;
  query.placeholder = "Название";
  query.setAttribute("aria-label", `Поиск · ${spec.label}`);
  const results = element("div", undefined, "catalog-reference-results");
  const message = element("div");
  message.setAttribute("role", "status");
  const find = button("Найти", async () => {
    if (find.disabled || !query.value.trim()) return;
    find.disabled = true;
    message.textContent = "Ищем…";
    results.replaceChildren();
    const params = new URLSearchParams({query: query.value});
    try {
      const data = await json(`/${state.kind}/references/${spec.path}?${params}`);
      message.textContent = data.entries.length ? "" : "Нет совпадений.";
      for (const entry of data.entries) {
        results.append(button(entry.name, () => {
          if (!state.referenceLabels.has(spec.path)) state.referenceLabels.set(spec.path, new Map());
          state.referenceLabels.get(spec.path).set(entry.entry_id, entry.name);
          selected.textContent = entry.name;
          setField(spec, entry.entry_id);
          lookup.open = false;
        }));
      }
    } catch (error) {
      message.textContent = error.message;
    } finally {
      find.disabled = false;
    }
  });
  query.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      find.click();
    }
  });
  actions.append(query, find);
  lookup.append(element("summary", "Выбрать по названию"), actions, message, results);
  if (spec.nullable) lookup.append(button("Снять связь", () => {
    selected.textContent = "Не указано";
    setField(spec, null);
    lookup.open = false;
  }));
  const content = element("div", undefined, "catalog-field-control");
  content.append(selected, lookup);
  if (spec.help) content.append(element("small", spec.help));
  block.append(element("span", spec.label), content);
  return block;
}

function statEditor(spec, value) {
  const block = element("div", undefined, "field catalog-wide");
  const label = element("label", spec.label, "field");
  const mode = element("select");
  mode.append(new Option("Нет", "none"), new Option("Да", "custom"));
  mode.value = Object.keys(value ?? {}).length ? "custom" : "none";
  label.append(mode);
  const details = element("div", undefined, "catalog-stat-details");
  const rows = element("div", undefined, "catalog-stat-rows");
  function sync() {
    details.hidden = mode.value !== "custom";
    const entries = [...rows.children].map((row) => {
      const stat = row.querySelector("select");
      const amount = row.querySelector("input");
      stat.disabled = amount.disabled = details.hidden;
      stat.required = amount.required = !details.hidden;
      amount.setCustomValidity(!details.hidden && amount.value !== "" && Number(amount.value) === 0
        ? "Укажите ненулевое изменение характеристики." : "");
      return [stat.value, Number(amount.value)];
    });
    const seen = new Set();
    for (const row of rows.children) {
      const select = row.querySelector("select");
      select.setCustomValidity(!details.hidden && seen.has(select.value) ? "Этот параметр уже добавлен." : "");
      if (select.value) seen.add(select.value);
    }
    setField(spec, mode.value === "none" ? {} : Object.fromEntries(entries));
  }
  function addStat(code = "", modifier = "") {
    const row = element("div", undefined, "catalog-stat");
    const stat = element("select");
    stat.setAttribute("aria-label", "Характеристика");
    appendOptions(stat, spec.stat_choices, code, "Выбрать характеристику");
    const amount = element("input");
    amount.type = "number";
    amount.step = "1";
    amount.min = "-2147483648";
    amount.max = "2147483647";
    amount.setAttribute("aria-label", "Изменение характеристики");
    amount.value = modifier;
    stat.addEventListener("change", sync);
    amount.addEventListener("input", sync);
    row.append(stat, amount, button("Убрать", () => {
      row.remove();
      if (!rows.children.length) mode.value = "none";
      sync();
    }));
    rows.append(row);
  }
  for (const [code, modifier] of Object.entries(value ?? {})) addStat(code, modifier);
  details.hidden = mode.value !== "custom";
  details.append(rows, button("Добавить характеристику", () => { addStat(); sync(); }));
  mode.addEventListener("change", () => {
    if (mode.value === "custom" && !rows.children.length) addStat();
    sync();
  });
  block.append(label, details);
  return block;
}

function stageEditor(spec, original) {
  const block = element("div", undefined, "field catalog-wide");
  const stages = original.map((stage) => ({...stage}));
  const list = element("div", undefined, "catalog-stage-list");
  const sync = () => setField(spec, stages.map((stage) => ({...stage})));
  function render() {
    list.replaceChildren(...stages.map((stage, index) => {
      const card = element("fieldset", undefined, "catalog-stage");
      card.append(element("legend", stage.name || "Новая стадия"));
      for (const [key, title, tag] of [["name", "Название", "input"], ["description", "Описание", "textarea"]]) {
        const label = element("label", undefined, "field");
        const input = element(tag);
        input.value = stage[key];
        if (key === "name") {
          input.required = true;
          input.maxLength = 256;
        }
        input.addEventListener("input", () => {
          stage[key] = input.value;
          if (key === "name") card.firstElementChild.textContent = input.value.trim() || "Новая стадия";
          sync();
        });
        label.append(element("span", title), input);
        card.append(label);
      }
      card.append(button("Убрать стадию", () => {
        stages.splice(index, 1);
        render();
        sync();
        add.focus();
      }));
      return card;
    }));
  }
  const add = button("Добавить стадию", () => {
    stages.push({code: crypto.randomUUID(), name: "", description: ""});
    render();
    sync();
    list.lastElementChild.querySelector("input").focus();
  });
  block.append(
    element("span", spec.label),
    element("small", "Игрок выбирает стадию в досье. Изменение применяется после одобрения заявки."),
    list, add,
  );
  render();
  return block;
}

function displayValue(spec, value) {
  if (value == null || value === "") return spec?.type === "equipment_stats" ? "Нет" : "Не указано";
  if (!spec) return typeof value === "number" ? formatNumber(value) : String(value);
  if (spec.type === "stage_text") {
    return value.map((stage) => [stage.name, stage.description].filter(Boolean).join("\n")).join("\n\n") || "Стадий нет";
  }
  if (spec.type === "owner_users") {
    return value.length
      ? value.map((id) => state.referenceLabels.get(spec.path)?.get(id) ?? `Игрок ${id}`).join(", ")
      : "Нет";
  }
  if (typeof value === "boolean") return value ? "Да" : "Нет";
  if (spec.type === "equipment_stats") {
    const names = new Map(spec.stat_choices.map((choice) => [choice.value, choice.label]));
    return Object.entries(value).map(([code, amount]) => `${names.get(code) ?? code} ${amount > 0 ? "+" : ""}${formatNumber(amount)}`).join("\n")
      || "Нет";
  }
  const label = spec.choices.find((choice) => String(choice.value) === String(value))?.label
    ?? state.referenceLabels.get(spec.path)?.get(value);
  if (label) return label;
  if (spec.type === "reference") return "Название недоступно";
  return spec.type === "decimal" || typeof value === "number" ? formatNumber(value) : String(value);
}

function renderReview(data) {
  const body = $("review-body");
  body.replaceChildren();
  const heading = $("review-title");
  heading.textContent = data.issues.length ? "Проверьте заполнение" : "Предпросмотр изменений";
  $("review").classList.toggle("has-issues", data.issues.length > 0);
  if (data.issues.length) {
    const issues = element("ul", undefined, "catalog-error");
    for (const issue of data.issues) issues.append(element("li", issue));
    body.append(issues);
  } else {
    body.append(element("p", `Ссылок на запись · ${data.usage_count}`, "catalog-note"));
    if (data.access?.length) {
      const requirements = element("dl", undefined, "catalog-access-summary");
      for (const {label, value} of data.access) {
        requirements.append(element("dt", label), element("dd", value));
      }
      const confirm = element("input");
      confirm.id = "catalog-access-confirm";
      confirm.type = "checkbox";
      confirm.checked = Boolean(data.reviewed?.confirm_access);
      confirm.addEventListener("change", () => {
        state.confirmAccess = confirm.checked;
        previewEntry(true);
      });
      const approval = element("label", undefined, "catalog-switch");
      approval.append(confirm, document.createTextNode("Условия изучения проверены"));
      body.append(requirements, approval);
      if (confirm.checked) {
        body.append(element("p", "После сохранения техника станет доступна по указанным условиям изучения."));
      }
    }
    if (data.changes.length) {
      const list = element("dl", undefined, "catalog-diff");
      const specs = new Map(state.specs.map((spec) => [spec.path, spec]));
      for (const change of data.changes) {
        if (change.path === "fields.code") continue;
        const spec = specs.get(change.path);
        const row = element("div");
        row.append(element("dt", spec.label));
        for (const [side, caption] of [["before", "Было"], ["after", "Будет"]]) {
          const value = element("dd");
          value.append(element("span", caption), element("p", change[side + "_label"] ?? displayValue(spec, change[side])));
          row.append(value);
        }
        list.append(row);
      }
      body.append(list);
    } else if (!data.reviewed?.confirm_access) {
      body.append(element("p", "Нет изменений для сохранения."));
    }
  }
  $("review").hidden = false;
}

for (const tab of kindButtons) tab.addEventListener("click", () => interact(async () => {
  if (!features.busy && tab.dataset.kind !== state.kind && await discardDraft()) await loadKind(tab.dataset.kind);
}));
$("catalog-search").addEventListener("submit", (event) => {
  event.preventDefault();
  searchEntries();
});
$("catalog-query").addEventListener("input", () => searchEntries(220));
$("clear-query").addEventListener("click", () => {
  $("catalog-query").value = "";
  $("catalog-query").focus();
  searchEntries();
});
$("catalog-sort").addEventListener("change", (event) => {
  state.sort = event.target.value;
  state.offset = 0;
  loadEntries();
});
$("clear-filters").addEventListener("click", () => {
  state.filters = {};
  for (const select of $("catalog-filters").querySelectorAll("select")) select.value = select.dataset.default;
  $("catalog-sort").focus();
  state.offset = 0;
  loadEntries();
});
$("list-retry").addEventListener("click", loadEntries);
$("previous-page").addEventListener("click", () => interact(async () => {
  state.offset = Math.max(0, state.offset - state.pageSize);
  await loadEntries();
}));
$("next-page").addEventListener("click", () => interact(async () => {
  state.offset += state.pageSize;
  await loadEntries();
}));
$("new-entry").addEventListener("click", async () => {
  if (!state.busy && await discardDraft()) selectEntry({values: {}}, true);
});
$("catalog-preset").addEventListener("change", async ({target}) => {
  if (!await discardDraft()) {
    target.value = state.preset;
    return;
  }
  state.preset = target.value;
  state.edits.clear();
  state.profiles.clear();
  const preset = state.presets.find(({id}) => id === state.preset);
  for (const [group, fields] of Object.entries(preset?.values ?? {})) {
    if (group !== "fields") state.profiles.set(group, true);
    for (const [name, value] of Object.entries(fields)) state.edits.set(`${group}.${name}`, value);
  }
  renderFields();
  changed();
});
$("return-to-list").addEventListener("click", () => showDetail(false));
$("reload-entry").addEventListener("click", () => openEntry(state.entry.entry_id, true));
$("copy-entry").addEventListener("click", async () => {
  if (state.busy || !await discardDraft()) return;
  const original = state.entry;
  const values = structuredClone(original.values);
  delete values.fields.name;
  delete values.fields.code;
  selectEntry({
    name: state.kind === "item" ? "Новый предмет" : "Новая боевая техника",
    values,
    reference_labels: original.reference_labels,
    copy_from: original.entry_id,
    copy_revision: original.revision,
    automatic_activation: original.automatic_activation,
    access_pending: original.access_pending,
    legacy_capacity: original.legacy_capacity,
  }, true);
  if (!original.access_pending && !original.legacy_capacity) {
    status("editor-status", `На основе «${original.name}». Укажите название новой записи.`);
  }
});
let deletionImpact = null;
let deletionLookup = null;
const dependencyScope = {
  dossier: "Уберём из досье",
  history: "Сохраним в истории",
  blocked: "Требуется вручную убрать связь",
};

function renderDeletionDependencies(groups) {
  $("delete-dependencies").replaceChildren(...groups.map((group) => {
    const section = element("section");
    const title = element("h3", `${group.label} · ${group.count}`);
    const entries = element("ul");
    for (const entry of group.entries) {
      const item = element("li");
      if (entry.request_id || entry.character_id) {
        const link = element("a", entry.label);
        link.href = entry.request_id
          ? `/app/admin#requests/${encodeURIComponent(entry.request_id)}`
          : `/app/admin#characters/${encodeURIComponent(entry.character_id)}`;
        item.append(link);
      } else item.textContent = entry.label;
      entries.append(item);
    }
    if (group.count > group.entries.length) {
      entries.append(element("li", `Ещё ${group.count - group.entries.length}`));
    }
    section.append(title, element("small", dependencyScope[group.scope]), entries);
    return section;
  }));
}

$("delete-entry").addEventListener("click", async () => {
  if (state.busy || !await discardDraft()) return;
  const dialog = $("delete-dialog");
  const confirm = $("confirm-delete-entry");
  const description = $("delete-description");
  const {entry_id, name} = state.entry;
  deletionImpact = null;
  const lookup = new AbortController();
  deletionLookup = lookup;
  dialog.returnValue = "";
  confirm.disabled = true;
  confirm.textContent = "Удалить запись";
  description.textContent = `Проверяем, где используется «${name}»…`;
  $("delete-dependencies").replaceChildren();
  dialog.showModal();
  try {
    const impact = await json(`/${state.kind}/entries/${entry_id}/dependencies`, undefined, lookup.signal);
    if (!dialog.open || lookup.signal.aborted) return;
    deletionImpact = impact;
    renderDeletionDependencies(impact.groups);
    const {dossier, blocked, history} = impact.counts;
    if (blocked) {
      description.textContent = "Чтобы удалить запись, сначала устраните указанные ниже связи.";
    } else {
      const messages = [`«${name}» исчезнет из справочника.`];
      if (dossier) messages.push("Связи с досье будут удалены у всех указанных персонажей.");
      if (history) messages.push("Данные заявок и импорта сохранятся.");
      description.textContent = messages.join(" ");
      confirm.textContent = dossier || history ? "Удалить со связями" : "Удалить запись";
      confirm.disabled = false;
    }
  } catch (error) {
    if (dialog.open && !lookup.signal.aborted) description.textContent = error.message;
  }
});
$("delete-dialog").addEventListener("close", ({target}) => {
  const impact = deletionImpact;
  deletionImpact = null;
  deletionLookup?.abort();
  deletionLookup = null;
  if (target.returnValue !== "delete" || !impact) return;
  interact(async () => {
    const {entry_id, revision} = state.entry;
    const params = new URLSearchParams({revision, impact_revision: impact.revision});
    await apiRequest(`${root}/${state.kind}/entries/${entry_id}?${params}`, {method: "DELETE"});
    selectEntry(null);
    await loadEntries();
    status("editor-status", "Запись удалена.");
    showDetail(false);
  });
});
async function previewEntry(focusAccess = false) {
  if (!state.entry || state.conflict) return;
  await interact(async () => {
    state.reviewed = null;
    $("review").hidden = true;
    status("editor-status", "Проверяем изменения…");
    const data = await json(`/${state.kind}/preview`, {
      entry_id: state.entry.entry_id ?? null,
      expected_revision: state.entry.revision ?? null,
      ...(state.entry.copy_from ? {copy_from: state.entry.copy_from, copy_revision: state.entry.copy_revision} : {}),
      ...(state.confirmAccess ? {confirm_access: true} : {}),
      values: patchValues(),
    });
    status("editor-status");
    renderReview(data);
    if (!data.issues.length && (data.changes.length || data.reviewed?.confirm_access)) state.reviewed = data.reviewed;
  });
  if (!$("review").hidden) {
    (focusAccess && $("catalog-access-confirm") || $("review-title")).focus();
  }
}
$("catalog-form").addEventListener("submit", (event) => {
  event.preventDefault();
  previewEntry();
});
$("save-entry").addEventListener("click", () => interact(async () => {
  if (!state.reviewed) return;
  status("editor-status", "Сохраняем…");
  const row = await json(`/${state.kind}/save`, state.reviewed);
  selectEntry(row, true);
  status("editor-status", "Изменения сохранены.");
  await loadEntries();
}));
guardDraftNavigation(dirty, "Правки в открытой записи ещё не сохранены. При переходе они будут потеряны.");

async function start() {
  if (!startTelegram()) {
    status("start", "Открой управление через меню бота в Telegram.");
    return;
  }
  try {
    await loadKind("item");
    $("start").hidden = true;
    $("catalog").hidden = false;
  } catch (error) {
    status("start", error.status === 403 ? "Каталоги доступны только суперадминистраторам." : error.message, true);
  }
}

start();
