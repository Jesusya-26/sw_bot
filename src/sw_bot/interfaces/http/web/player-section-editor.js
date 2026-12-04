import {button, display, field, formatNumber, node} from "./player-ui.js";
import {reviewNotifications} from "./review-notifications.js";
import {apiRequest} from "./telegram.js";

const drafts = new Map();
const fieldsIn = (config) => config.groups.flatMap((group) => group.fields);
const statCategories = [
  ["talent", "Таланты"],
  ["skill", "Навыки"],
  ["chakra_control", "Контроль чакры"],
];
const compactStatLabels = {base: "База", bonus: "Пост. бонус", temporary: "Врем. бонус"};
const isNumeric = (spec) => ["number", "decimal", "integer"].includes(spec.type) && !spec.search_kind;

export function hasSectionDrafts() {
  return [...drafts.values()].some(({base, values, additions, reason, priorQuantities}) =>
    additions.size || priorQuantities.size || reason.trim() || Object.keys(base).some((key) => base[key] !== values[key]),
  );
}

export function dossierSectionDrafts(characterId) {
  const prefix = "player:" + characterId + ":";
  return [...drafts].flatMap(([key, draft]) => {
    if (!key.startsWith(prefix)) return [];
    const {errors, payload} = collect(draft);
    if (!payload && !Object.keys(errors).length) return [];
    return [{section: draft.config.section, errors, payload}];
  });
}

export function clearDossierSections(characterId, patches) {
  for (const [section, patch] of Object.entries(patches)) {
    const key = "player:" + characterId + ":" + section;
    const draft = drafts.get(key);
    if (draft && collect(draft).payload?.submission_key === patch.submission_key) drafts.delete(key);
  }
}

export function discardDossierSections(characterId) {
  const prefix = "player:" + characterId + ":";
  for (const key of drafts.keys()) if (key.startsWith(prefix)) drafts.delete(key);
}

function numeric(value, spec) {
  const text = value.trim().replace(",", ".");
  if (!text && spec.nullable) return "";
  const match = text.match(/^([+-]?)(?:(\d+)(?:\.(\d+))?|\.(\d+))$/);
  const precision = (String(spec.step || "1").split(".")[1] || "").length;
  const fraction = (match?.[3] || match?.[4] || "").replace(/0+$/, "");
  const parsed = Number(text);
  if (!match || fraction.length > precision || (spec.min != null && parsed < Number(spec.min))
    || (spec.max != null && parsed > Number(spec.max))) {
    throw new Error(precision ? "Введи допустимое число." : "Введи допустимое целое число.");
  }
  const integer = (match[2] || "0").replace(/^0+(?=\d)/, "");
  const signed = match[1] === "-" && (integer !== "0" || fraction) ? "-" : "";
  return signed + integer + (fraction ? "." + fraction : "");
}

function editableValues(config) {
  return Object.fromEntries(fieldsIn(config).map((spec) => [
    spec.key, spec.type === "boolean" ? spec.value === true
      : isNumeric(spec) ? formatNumber(spec.value) : String(spec.value ?? ""),
  ]));
}

function localDraft(config, admin) {
  const key = (admin ? "admin:" : "player:") + config.character_id + ":" + config.section;
  if (!drafts.has(key)) {
    const base = editableValues(config);
    drafts.set(key, {config, base, values: {...base}, additions: new Map(), reason: "", priorQuantities: new Map()});
  }
  return {key, draft: drafts.get(key)};
}

function replaceBase(draft, config) {
  const base = editableValues(config);
  const values = {...base};
  for (const key of Object.keys(base)) {
    if (Object.hasOwn(draft.values, key) && draft.values[key] !== draft.base[key]) values[key] = draft.values[key];
  }
  Object.assign(draft, {base, values, config});
}

function originalNumber(value, spec) {
  try {
    return numeric(value, {...spec, min: undefined, max: undefined});
  } catch {
    return value;
  }
}

function readonly(spec) {
  return spec.readonly || spec.read_only;
}

function isRemove(spec) {
  return spec.type === "boolean" && spec.key.endsWith(":remove");
}

function itemQuantity(spec) {
  return /^item:\d+:quantity$/.test(spec.key);
}

function isZero(value) {
  return /^[+]?0+(?:[.,]0+)?$/.test(value.trim());
}

function fieldAvailable(spec, values) {
  return !spec.depends_on || spec.visible_when.includes(values[spec.depends_on]);
}

function quantityRemoved(draft, spec) {
  return draft.priorQuantities.has(spec.key)
    || (!isZero(draft.base[spec.key]) && isZero(draft.values[spec.key]));
}

function editedFields(draft) {
  return draft.config.groups.flatMap(({fields}) => {
    const remove = fields.find(isRemove);
    if (remove && draft.values[remove.key]) return [remove];
    const quantity = fields.find(itemQuantity);
    if (quantity && quantityRemoved(draft, quantity)) return [quantity];
    return fields.filter((spec) => !readonly(spec) && fieldAvailable(spec, draft.values));
  });
}

function prepareValue(value, spec) {
  if (["boolean", "choice"].includes(spec.type)) return value;
  if (["text", "textarea"].includes(spec.type)) {
    const trimmed = value.trim();
    if (!spec.nullable && !trimmed) throw new Error("Заполни поле.");
    if (spec.max_length && trimmed.length > spec.max_length) throw new Error("Сократи текст.");
    return trimmed;
  }
  return numeric(value, spec);
}

function collect(draft) {
  const errors = {};
  const changes = {};
  for (const spec of editedFields(draft)) {
    if (itemQuantity(spec) && quantityRemoved(draft, spec)) {
      changes[spec.key] = "0";
      continue;
    }
    const value = draft.values[spec.key];
    if (value === draft.base[spec.key]) continue;
    try {
      const prepared = prepareValue(value, spec);
      const base = ["number", "decimal", "integer"].includes(spec.type)
        ? originalNumber(draft.base[spec.key], spec) : draft.base[spec.key];
      if (prepared !== base) changes[spec.key] = prepared;
    } catch (failure) {
      errors[spec.key] = failure.message;
    }
  }
  const additions = [];
  for (const item of draft.additions.values()) {
    if (draft.config.add_kind === "feature") {
      const feature = {};
      for (const spec of draft.config.addition_fields) {
        try {
          feature[spec.key] = prepareValue(item[spec.key], spec);
          if (!spec.nullable && !feature[spec.key]) throw new Error("Заполни поле.");
        } catch (failure) {
          errors["add:" + item.id + ":" + spec.key] = failure.message;
        }
      }
      additions.push(feature);
      continue;
    }
    try {
      additions.push(draft.config.add_kind === "item"
        ? {id: item.id, quantity: numeric(item.quantity, {step: "0.001", min: "0.001"})}
        : {id: item.id});
    } catch (failure) {
      errors["add:" + item.id] = failure.message;
    }
  }
  if (Object.keys(errors).length) return {errors};
  if (!Object.keys(changes).length && !additions.length) return {errors, payload: null};
  const {character_id, revision} = draft.config;
  const body = {character_id, revision, changes, additions, reason: draft.reason.trim()};
  const signature = JSON.stringify(body);
  if (draft.attempt?.signature !== signature) draft.attempt = {signature, key: crypto.randomUUID()};
  return {errors, payload: {...body, submission_key: draft.attempt.key}};
}

function createControl(spec, value, change) {
  const input = node(spec.type === "choice" ? "select" : spec.type === "textarea" ? "textarea" : "input");
  if (spec.type === "choice") {
    if (!spec.options.some((option) => option.value === "")) {
      const placeholder = new Option(spec.key?.endsWith(":stage") ? "Стадия не указана" : "Не указано", "");
      placeholder.disabled = !spec.nullable;
      input.append(placeholder);
    }
    input.append(...spec.options.map((option) => new Option(
      spec.key?.endsWith(":parent_item_id") ? formatContainer(option.label) : option.label, option.value,
    )));
    input.value = value;
    const description = node("small", "", "player-muted");
    const update = () => {
      description.textContent = spec.options.find((option) => option.value === input.value)?.description ?? "";
    };
    update();
    input.addEventListener("change", () => {
      update();
      change(input.value);
    });
    const result = field(spec.label, input);
    if (spec.options.some((option) => option.description)) result.append(description);
    return {result, input};
  }
  if (spec.type === "boolean") {
    input.type = "checkbox";
    input.checked = value;
  } else {
    if (spec.type === "textarea") input.rows = 3;
    else input.type = "text";
    if (spec.max_length) input.maxLength = spec.max_length;
    if (spec.nullable && spec.type !== "textarea" && spec.type !== "text") input.placeholder = "—";
    if (spec.min != null && Number(spec.min) >= 0) {
      input.inputMode = String(spec.step ?? "1") === "1" ? "numeric" : "decimal";
    }
    input.value = isNumeric(spec) ? formatNumber(value) : value;
  }
  input.addEventListener("input", () => change(spec.type === "boolean" ? input.checked : input.value));
  const result = field(spec.label, input, spec.selection_label ? "Сейчас · " + spec.selection_label : "");
  if (spec.compactLabel) {
    const label = result.firstElementChild;
    label.replaceChildren(
      node("span", spec.label, "dossier-stat-label-full"),
      node("span", spec.compactLabel, "dossier-stat-label-short"),
    );
    input.setAttribute("aria-label", spec.label);
  }
  if (spec.type === "boolean") result.classList.add("dossier-check");
  return {result, input};
}

function formatContainer(label) {
  return label.replace(/× ([+-]?\d+\.\d+)(?=, |$)/g, (_, quantity) => "× " + formatNumber(quantity));
}

function diff(changes, admin) {
  const panel = node("div", "", "player-diff");
  for (const change of changes) {
    const row = node("article");
    row.append(node("h4", change.label));
    const values = node("dl");
    for (const [label, value] of [["Сейчас", change.before], [admin ? "Предложено" : "После одобрения", change.after]]) {
      const pair = node("div");
      pair.append(node("dt", label), node("dd", display(value, true)));
      values.append(pair);
    }
    row.append(values);
    panel.append(row);
  }
  return panel;
}

function featureAdditions(draft, changed, bindError) {
  const panel = node("div", "", "dossier-catalog");
  const rows = node("div");
  const add = button("Добавить особенность");
  const specs = draft.config.addition_fields;
  panel.append(rows, add);

  function append(item) {
    const row = node("fieldset");
    row.append(node("legend", "Новая особенность"));
    const grid = node("div", "", "dossier-inline-fields dossier-record-fields");
    for (const spec of specs) {
      const control = createControl(spec, item[spec.key], (value) => {
        item[spec.key] = value;
        changed();
      });
      if (spec.type === "textarea") control.result.classList.add("dossier-inline-wide");
      bindError("add:" + item.id + ":" + spec.key, control);
      grid.append(control.result);
    }
    const remove = button("Убрать из заявки");
    remove.addEventListener("click", () => {
      draft.additions.delete(item.id);
      row.remove();
      changed();
      add.focus();
    });
    row.append(grid, remove);
    rows.append(row);
    return grid.querySelector("input, select, textarea");
  }

  add.addEventListener("click", () => {
    const item = Object.fromEntries(specs.map((spec) => [spec.key, String(spec.value ?? "")]));
    item.id = crypto.randomUUID();
    draft.additions.set(item.id, item);
    append(item)?.focus();
    changed();
  });
  draft.additions.forEach(append);
  return panel;
}

function catalogLookup(context, search, kind, notice, show, choose, active) {
  let timer;
  let pending;
  let generation = 0;
  let matches = [];
  function clear() {
    clearTimeout(timer);
    pending?.abort();
    pending = null;
    generation++;
    matches = [];
    show(matches);
    notice.textContent = "";
  }
  function lookup() {
    clear();
    const current = generation;
    const query = search.value.trim();
    if (!query) return;
    notice.textContent = "Ищем в справочнике…";
    timer = setTimeout(async () => {
      if (!active()) return;
      const request = new AbortController();
      pending = request;
      const deadline = setTimeout(() => {
        if (pending === request) pending = null;
        request.abort();
        if (current === generation && active()) notice.textContent = "Справочник долго отвечает. Нажми Enter, чтобы повторить поиск.";
      }, 7000);
      try {
        const result = await context.json("/catalog/" + kind + "?" + new URLSearchParams({q: query}), {signal: request.signal});
        if (request.signal.aborted || current !== generation || !active()) return;
        matches = result.matches;
        show(matches);
        notice.textContent = matches.length ? "" : "Совпадений пока нет.";
      } catch (failure) {
        if (request.signal.aborted || current !== generation || !active() || context.handleAuth(failure)) return;
        notice.textContent = failure.message;
      } finally {
        clearTimeout(deadline);
        if (pending === request) pending = null;
      }
    }, 280);
  }
  search.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    const exact = matches.find((item) => item.exact);
    if (exact) choose(exact);
    else if (!pending) lookup();
  });
  search.addEventListener("input", lookup);
  return clear;
}

function catalogResult(item, label, choose) {
  const row = node("li");
  const description = node("div");
  description.append(node("strong", item.name));
  if (item.details) description.append(node("small", item.details));
  if (item.access_pending) description.append(node("small", "Доступ требует подтверждения"));
  if (item.exact) description.append(node("small", "Точное совпадение"));
  const select = button(label);
  select.setAttribute("aria-label", label + " " + item.name);
  select.addEventListener("click", () => choose(item));
  row.append(description, select);
  return row;
}

async function reviewTechniqueAccess(context, kind, item, review, add) {
  const path = "/app/admin/catalog/" + kind;
  const request = async (endpoint, data) => (await apiRequest(path + endpoint, data && {
    method: "POST", body: JSON.stringify(data),
  })).json();
  const status = node("p", "Загружаем условия доступа…", "player-notice");
  status.setAttribute("role", "status");
  review.replaceChildren(status);
  const active = () => context.active() && status.isConnected;
  const report = (failure) => {
    if (active() && !context.handleAuth(failure)) status.textContent = failure.message;
  };
  try {
    const entry = await request("/entries/" + item.id);
    if (!active()) return;
    if (!entry.access_pending) {
      add({...item, name: entry.name, access_pending: false});
      return;
    }
    const result = await request("/preview", {
      entry_id: item.id, expected_revision: entry.revision, values: {}, confirm_access: true,
    });
    if (!active()) return;
    if (!result.reviewed) {
      status.textContent = result.issues.join(" ");
      return;
    }
    const restrictions = node("dl");
    for (const {label, value} of result.access) {
      const restriction = node("div");
      restriction.append(node("dt", label), node("dd", value));
      restrictions.append(restriction);
    }
    const confirm = button("Подтвердить доступ и добавить");
    const cancel = button("Отмена");
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      cancel.disabled = true;
      try {
        await request("/save", result.reviewed);
        if (active()) add({...item, name: entry.name, access_pending: false});
      } catch (failure) {
        report(failure);
        confirm.disabled = false;
        cancel.disabled = false;
      }
    });
    cancel.addEventListener("click", () => review.replaceChildren());
    const actions = node("div", "", "dossier-access-actions");
    actions.append(confirm, cancel);
    status.textContent = "";
    review.prepend(node("strong", entry.name), restrictions, actions);
    confirm.focus();
  } catch (failure) {
    report(failure);
  }
}

function searchControl(context, spec, value, change, active, selectedLabel) {
  const result = node("div", "", "dossier-lookup-control dossier-inline-wide");
  const input = node("input");
  input.type = "search";
  input.maxLength = 100;
  input.autocomplete = "off";
  input.placeholder = spec.search_kind === "author" ? "Имя персонажа" : "Введите название";
  let currentLabel = selectedLabel || (value === String(spec.value) ? spec.selection_label : "") || "";
  const clearSelection = button("Очистить");
  clearSelection.setAttribute("aria-label", "Очистить: " + spec.label);
  const notice = node("p", "", "player-notice");
  notice.setAttribute("role", "status");
  const list = node("ul", "", "dossier-catalog-list");
  list.addEventListener("pointerdown", (event) => {
    if (event.target.closest("button")) event.preventDefault();
  });
  function show(items) {
    list.replaceChildren(...items.map((item) => catalogResult(item, "Выбрать", choose)));
    list.hidden = !items.length;
  }
  function choose(item) {
    currentLabel = item?.name || "";
    clearSelection.disabled = !item;
    input.value = currentLabel;
    clear();
    change(item ? String(item.id) : "", item?.name);
    input.focus();
  }
  const clear = catalogLookup(context, input, spec.search_kind, notice, show, choose, () => active() && result.isConnected);
  input.value = currentLabel;
  input.addEventListener("focus", () => input.select());
  result.addEventListener("focusout", ({relatedTarget}) => {
    if (relatedTarget && result.contains(relatedTarget)) return;
    input.value = currentLabel;
    clear();
  });
  clearSelection.disabled = !value;
  clearSelection.addEventListener("click", () => choose(null));
  show([]);
  const control = node("div", "", "dossier-lookup-input");
  control.append(field(spec.label, input, spec.hint));
  if (spec.nullable) control.append(clearSelection);
  result.append(control, notice, list);
  return {result, input};
}

function equipmentGroups(groups, renderGroup) {
  const result = node("div", "", "dossier-editor-equipment");
  const byParent = new Map();
  const byId = new Set(groups.map((group) => group.item_id).filter(Boolean));
  for (const group of groups) {
    if (!group.item_id) {
      result.append(renderGroup(group));
      continue;
    }
    const key = byId.has(group.parent_id) ? group.parent_id : group.category;
    if (!byParent.has(key)) byParent.set(key, []);
    byParent.get(key).push(group);
  }
  function renderItems(rows) {
    const list = node("div", "", "dossier-editor-records");
    const stacks = new Map();
    for (const row of rows) {
      const key = row.bundle?.key || row.item_id;
      if (!stacks.has(key)) stacks.set(key, []);
      stacks.get(key).push(row);
    }
    for (const items of stacks.values()) {
      const [first] = items;
      if (items.length > 1) {
        const detail = node("details", "", "dossier-item dossier-item-editor");
        const item = node("span");
        item.append(node("strong", first.title));
        if (first.description) item.append(node("small", first.description));
        const summary = node("summary");
        summary.append(item, node("span", "× " + formatNumber(first.bundle.quantity), "dossier-item-count"));
        const instances = node("div", "", "dossier-stack-editor dossier-equipment-contents");
        const choice = node("select");
        choice.append(...items.map((_, index) => new Option(`${index + 1} из ${items.length}`, String(index))));
        const current = node("div");
        function editInstance() {
          const item = items[Number(choice.value)];
          const editor = renderGroup(item, item.title);
          editor.open = true;
          current.replaceChildren(editor);
        }
        choice.addEventListener("change", editInstance);
        detail.addEventListener("toggle", () => {
          if (detail.open && !current.childElementCount) editInstance();
        });
        instances.append(field("Экземпляр", choice), current);
        detail.append(summary, instances);
        list.append(detail);
        continue;
      }
      const editor = renderGroup(first);
      if (byParent.has(first.item_id)) {
        const nested = node("div", "", "dossier-equipment-contents");
        nested.append(node("h5", "Содержимое"), renderItems(byParent.get(first.item_id)));
        editor.append(nested);
      }
      list.append(editor);
    }
    return list;
  }
  for (const [location, label] of [["equipped", "Надето"], ["carried", "С собой"], ["storage", "Хранилище"]]) {
    const items = byParent.get(location);
    if (!items?.length) continue;
    const area = node("section", "", "dossier-editor-category");
    area.append(node("h4", label), renderItems(items));
    result.append(area);
  }
  return result;
}

function catalogPanel(context, draft, changed, bindError, active) {
  const kind = draft.config.add_kind;
  const panel = node("div", "", "dossier-catalog");
  const search = node("input");
  search.type = "search";
  search.maxLength = 100;
  search.autocomplete = "off";
  const label = {combat: "Добавить боевую технику", social: "Добавить социальную технику", item: "Добавить предмет"}[kind];
  panel.append(field(label, search));
  const notice = node("p", "", "player-notice");
  notice.setAttribute("role", "status");
  const results = node("ul", "", "dossier-catalog-list");
  const selected = node("ul", "", "dossier-catalog-list");
  const access = node("div", "", "dossier-access-review");
  panel.append(notice, results, access, selected);

  function updateSelected() {
    selected.replaceChildren();
    for (const item of draft.additions.values()) {
      const row = node("li");
      const description = node("div");
      description.append(node("strong", item.name));
      if (kind === "item") {
        const control = createControl({label: "Количество", type: "number", step: "0.001", min: "0.001"}, item.quantity, (value) => {
          item.quantity = value;
          changed();
        });
        bindError("add:" + item.id, control);
        description.append(control.result);
      }
      const remove = button("Убрать");
      remove.setAttribute("aria-label", "Убрать " + item.name);
      remove.addEventListener("click", () => {
        draft.additions.delete(item.id);
        updateSelected();
        showResults();
        changed();
      });
      row.append(description, remove);
      selected.append(row);
    }
    selected.hidden = draft.additions.size === 0;
  }

  let matches = [];
  function select(item) {
    if (draft.additions.has(item.id)) return;
    access.replaceChildren();
    if (item.access_pending) {
      reviewTechniqueAccess(context, kind, item, access, select);
      return;
    }
    draft.additions.set(item.id, {...item, quantity: "1"});
    updateSelected();
    showResults();
    changed();
  }

  function showResults() {
    results.replaceChildren();
    for (const item of matches) {
      if (draft.additions.has(item.id)) continue;
      results.append(catalogResult(item, item.access_pending ? "Проверить доступ" : "Добавить", select));
    }
    results.hidden = !results.childElementCount;
  }

  catalogLookup(context, search, kind, notice, (items) => {
    matches = items;
    access.replaceChildren();
    showResults();
  }, select, active);
  updateSelected();
  return panel;
}

export async function mountSectionEditor(context, container, section, loaded = null) {
  const path = "/sections/" + encodeURIComponent(section);
  const load = () => context.json(path + "/edit");
  const latest = loaded || await load();
  if (!context.active()) return;
  if (section === "genomes" && !latest.groups.length) {
    container.replaceChildren(node("p", "У персонажа пока нет способностей со стадиями.", "dossier-view-empty"));
    return;
  }
  const {key, draft} = localDraft(latest, context.admin);
  if (draft.config.revision !== latest.revision && !draft.additions.size && !draft.priorQuantities.size && !draft.reason
      && Object.keys(draft.base).every((id) => draft.base[id] === draft.values[id])) {
    replaceBase(draft, latest);
  }
  const form = node("form", "", "dossier-inline");
  form.dataset.section = section;
  const active = () => context.active() && container.contains(form);
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  const error = node("p", "", "dossier-inline-error");
  error.setAttribute("role", "alert");
  const confirm = button("Подтвердить и отправить", "dossier-inline-primary");
  confirm.type = "submit";
  confirm.disabled = true;
  const retry = button("Проверить ещё раз");
  retry.hidden = true;
  const rebase = button("Обновить данные раздела");
  rebase.hidden = true;
  const preview = node("section", "", "player-preview");
  preview.hidden = true;
  const validation = new Map();
  let generation = 0;
  let timer;
  let proof = null;
  let working = false;
  let stale = draft.config.revision !== latest.revision;
  const notifications = reviewNotifications({...context, active}, latest.character_id);

  function bindError(name, control) {
    const message = node("small", "", "dossier-inline-field-error");
    const identifier = "dossier-error-" + section + "-" + name.replace(/[^\da-z_-]/gi, "-");
    message.id = identifier;
    message.hidden = true;
    control.input.setAttribute("aria-describedby", identifier);
    control.result.append(message);
    validation.set(name, {input: control.input, message});
  }

  function fieldErrors(errors) {
    for (const [name, {input, message}] of validation) {
      const text = errors?.[name];
      input.setAttribute("aria-invalid", typeof text === "string" && Boolean(text) ? "true" : "false");
      message.textContent = typeof text === "string" ? text : "";
      message.hidden = !message.textContent;
    }
  }

  function showFailure(failure, submitted = false) {
    if (!active() || context.handleAuth(failure)) return;
    status.textContent = "";
    fieldErrors(failure.fields);
    const canRetry = !failure.status || failure.status >= 500;
    if (!canRetry && (!submitted || failure.status === 409)) {
      proof = null;
      confirm.disabled = true;
      preview.hidden = true;
    }
    if (failure.status === 409) {
      stale = true;
      error.textContent = "Раздел изменился. Обнови его данные и проверь предложенные изменения.";
      retry.hidden = true;
      rebase.hidden = false;
    } else {
      error.textContent = failure.message;
      retry.hidden = !canRetry;
    }
  }

  function changed() {
    clearTimeout(timer);
    const request = ++generation;
    proof = null;
    confirm.disabled = true;
    retry.hidden = true;
    preview.hidden = true;
    error.textContent = stale ? "Раздел изменился. Черновик сохранён на экране." : "";
    rebase.hidden = !stale;
    status.textContent = "";
    const {errors, payload} = collect(draft);
    context.onDossierDraft?.();
    fieldErrors(errors);
    if (Object.keys(errors).length) {
      status.textContent = "Проверь отмеченные поля.";
      return;
    }
    if (!payload || stale) return;
    status.textContent = "Проверяем изменения…";
    timer = setTimeout(async () => {
      if (!active()) return;
      try {
        const checked = await context.json(path + "/preview", {method: "POST", body: JSON.stringify(payload)});
        if (request !== generation || !active()) return;
        status.textContent = "";
        preview.replaceChildren(node("h4", "Проверь изменения"), diff(checked.changes, context.admin), notifications.element);
        preview.hidden = !checked.changes.length;
        if (checked.changes.length) proof = {payload, token: checked.proof};
        confirm.disabled = !proof;
      } catch (failure) {
        if (request === generation) showFailure(failure);
      }
    }, 300);
  }

  const chosenCatalog = draft.chosenCatalog ??= new Map();

  function itemEditor(group, instanceTitle) {
    if (!group.item_id) return renderGroup(group);
    const parent = node("details", "", "dossier-item dossier-item-editor");
    const summary = node("summary");
    const item = node("span");
    item.append(node("strong", instanceTitle || group.title));
    const location = group.fields.find((spec) => spec.key.endsWith(":location"));
    const description = group.description
      || (!instanceTitle && group.instance_label && formatContainer(group.instance_label.slice(group.title.length + 3)))
      || location?.options.find((option) => option.value === location.value)?.label;
    if (description) item.append(node("small", description));
    summary.append(item);
    const quantity = group.fields.find(itemQuantity);
    if (quantity?.value) summary.append(node("span", "× " + formatNumber(quantity.value), "dossier-item-count"));
    parent.append(summary);
    function openFields() {
      if (!parent.open) return;
      summary.after(renderGroup(group, parent));
      parent.removeEventListener("toggle", openFields);
    }
    parent.addEventListener("toggle", openFields);
    return parent;
  }

  function renderGroup(group, itemPanel = null) {
    const groupFields = node("div", "", "dossier-editor-record");
    const header = node("div", "", "dossier-record-header");
    const balanceProposal = group.fields.some((spec) => spec.key === "wallet");
    const title = balanceProposal ? "Корректировка баланса по заявке" : group.title;
    if (title && !itemPanel) header.append(node("h4", title));
    const grid = node("fieldset", "", "dossier-inline-fields dossier-record-fields");
    if (title) grid.setAttribute("aria-label", title);
    const subgroups = new Map();
    const conditional = [];
    const remove = group.fields.find(isRemove);
    const quantity = group.fields.find(itemQuantity);
    const removable = remove || quantity;

    let updateRemoval;
    function updateAvailable() {
      for (const [spec, control] of conditional) {
        const visible = fieldAvailable(spec, draft.values);
        control.result.hidden = !visible;
        control.input.disabled = !visible;
      }
    }
    for (const spec of group.fields) {
      if (isRemove(spec)) continue;
      if (readonly(spec)) {
        const info = node("div", "", "dossier-readonly-field");
        info.append(node("span", spec.label), node("strong", display(spec.display_value ?? spec.value, isNumeric(spec))));
        grid.append(info);
        continue;
      }
      const containerField = group.item_id && spec.key.endsWith(":parent_item_id");
      const locationField = group.item_id && spec.key.endsWith(":location");
      const change = (value, label) => {
        draft.values[spec.key] = value;
        if (locationField || containerField) {
          const prefix = "item:" + group.item_id + ":";
          const other = locationField ? "parent_item_id" : "location";
          const otherKey = prefix + other;
          if (other === "parent_item_id" ? value : value || !draft.values[otherKey]) {
            draft.values[otherKey] = other === "location" && !value ? "carried" : "";
            validation.get(otherKey).input.value = draft.values[otherKey];
          }
        }
        if (spec.search_kind) chosenCatalog.set(spec.key, label);
        if (spec === quantity) {
          if (!isZero(value)) draft.priorQuantities.delete(spec.key);
          updateRemoval?.();
        }
        updateAvailable();
        changed();
      };
      const value = draft.values[spec.key];
      const compactLabel = section === "stats" ? compactStatLabels[spec.key.split(":").at(-1)] : null;
      const control = spec.search_kind
        ? searchControl(context, spec, value, change, active, chosenCatalog.get(spec.key))
        : createControl(compactLabel ? {...spec, compactLabel} : spec, value, change);
      bindError(spec.key, control);
      if (spec.type === "textarea" || containerField) control.result.classList.add("dossier-inline-wide");
      if (spec.depends_on) conditional.push([spec, control]);
      if (spec.subgroup_id) {
        if (!subgroups.has(spec.subgroup_id)) {
          const box = node("details", "", "dossier-editor-subgroup dossier-inline-wide");
          box.open = spec.expanded === true;
          const fields = node("div", "", "dossier-inline-fields");
          box.append(node("summary", spec.subgroup), fields);
          grid.append(box);
          subgroups.set(spec.subgroup_id, {box, fields});
        }
        const {box, fields} = subgroups.get(spec.subgroup_id);
        fields.append(control.result);
        if (value !== draft.base[spec.key]) box.open = true;
      } else {
        grid.append(control.result);
      }
    }
    updateAvailable();
    if (removable) {
      const toggle = button("");
      const removalStatus = node("span", "", "dossier-removal-status");
      removalStatus.setAttribute("role", "status");
      const removed = () => remove ? draft.values[remove.key] : quantityRemoved(draft, quantity);
      updateRemoval = () => {
        const pending = removed();
        toggle.textContent = pending ? "Вернуть" : "Убрать";
        toggle.setAttribute("aria-label", toggle.textContent + ": " + group.title);
        removalStatus.textContent = pending ? "Будет убрано" : "";
        grid.disabled = pending && Boolean(remove);
        (itemPanel || groupFields).classList.toggle("dossier-record-removed", pending);
      };
      toggle.addEventListener("click", () => {
        if (remove) {
          draft.values[remove.key] = !removed();
        } else {
          const restore = removed();
          const value = restore ? draft.priorQuantities.get(quantity.key) ?? draft.base[quantity.key] : "0";
          if (restore) draft.priorQuantities.delete(quantity.key);
          else draft.priorQuantities.set(quantity.key, draft.values[quantity.key]);
          draft.values[quantity.key] = value;
          validation.get(quantity.key).input.value = formatNumber(value);
        }
        updateRemoval();
        changed();
      });
      if (quantity) {
        const quantityField = validation.get(quantity.key).input.closest("label");
        const controls = node("div", "", "dossier-quantity-adjust");
        quantityField.before(controls);
        controls.append(quantityField, toggle, removalStatus);
      } else {
        const controls = node("div", "", "dossier-record-actions");
        controls.append(removalStatus, toggle);
        header.append(controls);
      }
      updateRemoval();
    }
    if (header.childElementCount) groupFields.append(header);
    if (!itemPanel && group.description) {
      const description = section === "stats" ? group.description.replace(
        /\(([+-]?\d+\.\d+)\)/g, (_, bonus) => "(" + formatNumber(bonus) + ")",
      ) : group.description;
      groupFields.append(node("p", description, "dossier-record-description"));
    }
    if (grid.childElementCount) groupFields.append(grid);
    return groupFields;
  }

  const groups = draft.config.groups;
  if (section === "stats") {
    for (const [category, title] of statCategories) {
      const matching = groups.filter((group) => (group.category || "talent") === category);
      if (!matching.length) continue;
      const area = node("section", "", "dossier-editor-category");
      area.append(node("h4", title), ...matching.map((group) => renderGroup(group)));
      form.append(area);
    }
  } else if (section === "equipment") {
    form.append(equipmentGroups(groups, itemEditor));
  } else {
    const records = node("div", "", "dossier-editor-records");
    records.append(...groups.map((group) => renderGroup(group)));
    if (records.childElementCount) form.append(records);
  }
  if (draft.config.add_kind === "feature") form.append(featureAdditions(draft, changed, bindError));
  else if (draft.config.add_kind) form.append(catalogPanel(context, draft, changed, bindError, active));
  const reason = node("textarea");
  reason.rows = 2;
  reason.value = draft.reason;
  reason.addEventListener("input", () => {
    draft.reason = reason.value;
    changed();
  });
  const actions = node("div", "", "player-form-actions");
  actions.append(confirm, retry, rebase);
  const reasonField = section === "genomes"
    ? field("Основание смены стадии", reason, "Укажи причину и добавь ссылки на тренировочные посты, если они нужны.")
    : field("Комментарий к заявке", reason, "При необходимости.");
  form.append(reasonField, status, error, preview, actions);
  container.replaceChildren(form);
  retry.addEventListener("click", changed);
  rebase.addEventListener("click", async () => {
    rebase.disabled = true;
    try {
      const refreshed = await load();
      if (!active()) return;
      if (refreshed.character_id !== draft.config.character_id) {
        error.textContent = "Активный персонаж изменился. Открой его досье.";
        return;
      }
      replaceBase(draft, refreshed);
      await mountSectionEditor(context, container, section, refreshed);
    } catch (failure) {
      showFailure(failure);
    } finally {
      if (active()) rebase.disabled = false;
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (working || !proof) return;
    const recipients = notifications.selection();
    if (recipients?.length === 0) return;
    working = true;
    const controls = [...form.querySelectorAll("button, input, textarea, select")].filter((control) => !control.disabled);
    for (const control of controls) control.disabled = true;
    error.textContent = "";
    status.textContent = "Отправляем заявку…";
    try {
      const body = JSON.stringify({...proof.payload, proof: proof.token, notification_recipients: recipients});
      const result = await context.json(path + "/submit", {method: "POST", body});
      drafts.delete(key);
      if (!active()) return;
      if (context.onCompleted) await context.onCompleted(result);
      else context.navigate("requests/" + result.request.id);
    } catch (failure) {
      showFailure(failure, true);
    } finally {
      working = false;
      if (active()) {
        for (const control of controls) control.disabled = false;
        confirm.disabled = stale || !proof;
      }
    }
  });
  changed();
}
