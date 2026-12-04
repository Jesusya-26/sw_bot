/** Preview and apply catalog edits from a user-supplied import file or pasted text. */
import {apiRequest, startTelegram} from "./telegram.js";
import {guardDraftNavigation} from "./draft-navigation.js";
import {formatNumber} from "./player-ui.js";
import {mountFilePicker} from "./app-file-picker.js";

const $ = (id) => document.getElementById(id);
const importFile = $("import-file");
const filePicker = mountFilePicker(importFile);
const BASE = "/app/admin/catalog/import/batches";
const LIMIT = 2_000_000;
const lines = {one: "строка", few: "строки", many: "строк", other: "строки"};
const plurals = new Intl.PluralRules("ru");
const OPERATIONS = {
  create: ["Будет создано", "Создать", "Создано"],
  update: ["Будет обновлено", "Обновить", "Обновлено"],
  skip: ["Пропустить", "Пропустить", "Пропущено"],
  conflict: ["Нужно выбрать совпадение", "Совпадения", ""],
  invalid: ["Есть ошибки", "Ошибки", ""],
};

const state = {
  batch: null,
  sourceName: "Вставленный текст",
  sourceChanged: true,
  busy: false,
  conflict: false,
  corrections: new Map(),
};

function element(tag, text = "", className = "") {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function status(id, text = "", tone = "") {
  const node = $(id);
  node.textContent = text;
  node.dataset.tone = tone;
  node.hidden = !text;
}

function updateControls() {
  const {batch, busy, sourceChanged, corrections, conflict} = state;
  for (const control of $("import-form").elements) control.disabled = busy;
  for (const control of $("import-rows").querySelectorAll("button, select, textarea")) {
    control.disabled = busy || sourceChanged || conflict || batch?.is_applied;
  }
  $("import-refresh").hidden = !conflict || sourceChanged;
  $("import-refresh").disabled = busy;
  $("import-apply").disabled = busy || sourceChanged || conflict || !batch?.confirmation || corrections.size > 0;
}

async function json(path, method, data) {
  const response = await apiRequest(path, {method, body: data === undefined ? undefined : JSON.stringify(data)});
  return response.json();
}

function sourceChanged() {
  state.sourceChanged = true;
  state.conflict = false;
  state.corrections.clear();
  status("import-source-status");
  if (state.batch && !state.batch.is_applied) {
    status("import-review-status", "Источник изменился. Проверьте записи ещё раз.");
  }
  updateControls();
}

async function interact(statusId, action) {
  if (state.busy) return;
  state.busy = true;
  updateControls();
  try {
    await action();
  } catch (error) {
    if (error.status === 409 && state.batch && !state.sourceChanged) state.conflict = true;
    status(statusId, error.message, "error");
  } finally {
    state.busy = false;
    updateControls();
  }
}

function changeTable(changes) {
  const table = element("table", "", "import-diff");
  table.setAttribute("aria-label", "Изменения полей");
  const header = table.createTHead().insertRow();
  for (const label of ["Поле", "Было", "Станет"]) {
    const heading = element("th", label);
    heading.scope = "col";
    header.append(heading);
  }
  const body = table.createTBody();
  const valueText = (value, numeric) => {
    if (typeof value === "boolean") return value ? "Да" : "Нет";
    if (value === "") return "Пусто";
    if (value == null) return "—";
    return numeric ? formatNumber(value) : value;
  };
  for (const change of changes) {
    const row = body.insertRow();
    const label = element("th", change.label);
    label.scope = "row";
    row.append(label);
    row.insertCell().textContent = valueText(change.before, change.numeric);
    row.insertCell().textContent = valueText(change.after, change.numeric);
  }
  return table;
}

function proposeRow(row, operation, values = {}) {
  if (state.sourceChanged || state.conflict || state.batch?.is_applied) return;
  interact("import-review-status", async () => {
    status("import-review-status", `Проверяем строку ${row.index + 1}…`);
    const data = await json(`${BASE}/${state.batch.id}/rows/${row.index}`, "PATCH",
      {version: state.batch.version, operation, ...values});
    state.corrections.delete(row.index);
    renderBatch(data);
    status("import-review-status", `Обновлён предпросмотр строки ${row.index + 1}.`);
    $("import-rows").querySelector(`[data-index="${row.index}"] > summary`)?.focus();
  });
}

function matchPicker(row) {
  const actions = element("form", "", "import-row-edit");
  const label = element("label", "", "import-field");
  label.append(element("span", "Совпадение в справочнике"));
  const select = element("select");
  select.required = true;
  const placeholder = element("option", "Выберите запись");
  placeholder.value = "";
  select.append(placeholder);
  for (const candidate of row.candidates) {
    const option = element("option", candidate.name);
    option.value = candidate.id;
    select.append(option);
  }
  label.append(select);
  const choose = element("button", "Обновить запись");
  choose.type = "submit";
  actions.addEventListener("submit", (event) => {
    event.preventDefault();
    proposeRow(row, "update", {entry_id: select.value});
  });
  actions.append(label, choose);
  return actions;
}

function correction(row) {
  const editor = element("details", "", "import-correction");
  editor.open = state.corrections.has(row.index);
  editor.append(element("summary", "Исправить исходную строку"));
  const label = element("label", "", "import-field");
  label.append(element("span", `Строка ${row.index + 1} в JSON`));
  const input = element("textarea");
  input.rows = 5;
  input.spellcheck = false;
  input.value = state.corrections.get(row.index) ?? row.source_json;
  input.addEventListener("input", () => {
    if (input.value === row.source_json) state.corrections.delete(row.index);
    else state.corrections.set(row.index, input.value);
    updateControls();
  });
  label.append(input);
  const check = element("button", "Проверить строку");
  check.type = "button";
  check.addEventListener("click", () => proposeRow(row, "correct", {source_json: input.value}));
  editor.append(label, check);
  return editor;
}

function renderRow(row, open, applied) {
  const detail = element("details", "", "import-row");
  detail.dataset.index = row.index;
  detail.dataset.operation = row.operation;
  detail.open = open;
  const summary = element("summary");
  summary.append(element("span", `${row.index + 1}. ${row.name}`, "import-row-title"),
    element("span", OPERATIONS[row.operation][applied ? 2 : 0], "import-row-status"));
  const body = element("div", "", "import-row-body");
  if (row.issues.length) {
    const issues = element("ul", "", "import-row-issues");
    for (const issue of row.issues) issues.append(element("li", issue));
    body.append(issues);
  }
  if (row.operation === "update" && row.entry_id) {
    body.append(element("p", "Запись сохранена", "import-note"));
  }
  if (row.changes.length && row.operation !== "skip") body.append(changeTable(row.changes));
  if (!row.changes.length && row.operation === "update") body.append(element("p", "Значения совпадают.", "import-note"));
  if (!applied) {
    if (row.operation === "conflict" && row.candidates.length) body.append(matchPicker(row));
    body.append(correction(row));
    if (row.operation !== "skip") {
      const skip = element("button", "Пропустить строку");
      skip.type = "button";
      skip.addEventListener("click", () => proposeRow(row, "skip"));
      body.append(skip);
    }
  }
  detail.append(summary, body);
  return detail;
}

function renderBatch(batch) {
  const rows = $("import-rows");
  const sameBatch = state.batch?.id === batch.id;
  const open = new Set(sameBatch ? Array.from(rows.querySelectorAll("details[data-index][open]"),
    (node) => Number(node.dataset.index)) : []);
  state.batch = batch;
  state.conflict = false;
  $("import-empty").hidden = true;
  $("import-actions").hidden = batch.is_applied;
  const count = batch.entries.length;
  status("import-batch-name", `${batch.name} · ${count} ${lines[plurals.select(count)]}`);
  const summary = $("import-summary");
  summary.hidden = false;
  summary.replaceChildren();
  for (const [operation, count] of Object.entries(batch.summary)) {
    if (!count) continue;
    const label = element("span");
    label.append(`${OPERATIONS[operation][batch.is_applied ? 2 : 1]} `, element("b", String(count)));
    summary.append(label);
  }
  const blocked = batch.entries.find((row) => row.operation === "invalid" || row.operation === "conflict");
  rows.replaceChildren(...batch.entries.map((row) => renderRow(row, open.has(row.index) || row === blocked, batch.is_applied)));
  updateControls();
}

$("import-kind").addEventListener("change", sourceChanged);
$("import-text").addEventListener("input", sourceChanged);
importFile.addEventListener("change", () => {
  const file = importFile.files[0];
  if (!file) return;
  $("import-text").value = "";
  filePicker.clear();
  state.sourceName = file.name.slice(0, 256);
  sourceChanged();
  interact("import-source-status", async () => {
    if (file.size > LIMIT) throw new Error("Файл больше 2 МБ. Разделите его на несколько пакетов.");
    let contents;
    try {
      contents = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
    } catch {
      throw new Error("Не удалось прочитать файл. Сохраните его в UTF-8 и загрузите ещё раз.");
    }
    if (!contents.trim()) throw new Error("Файл пуст. Добавьте хотя бы одну запись.");
    $("import-text").value = contents;
    filePicker.setName(file.name);
    status("import-source-status", "Файл прочитан. Нажмите «Проверить записи».");
  });
});

$("import-form").addEventListener("submit", (event) => {
  event.preventDefault();
  interact("import-source-status", async () => {
    const source = $("import-text").value;
    if (!source.trim()) throw new Error("Вставьте текст или выберите файл с записями.");
    if (new TextEncoder().encode(source).length > LIMIT) throw new Error("Источник больше 2 МБ. Разделите его на несколько пакетов.");
    const kind = $("import-kind").value;
    status("import-source-status", "Проверяем записи…");
    const batch = await json(BASE, "POST", {kind, source_text: source, source_name: state.sourceName});
    state.sourceChanged = false;
    state.corrections.clear();
    renderBatch(batch);
    status("import-source-status");
    status("import-review-status", batch.confirmation ? "" : "Исправьте ошибки и разберите совпадения перед применением.");
    $("import-title").focus();
  });
});

$("import-refresh").addEventListener("click", () => interact("import-review-status", async () => {
  const previousVersion = state.batch.version;
  const batch = await json(`${BASE}/${state.batch.id}`, "GET");
  state.corrections.clear();
  renderBatch(batch);
  if (batch.is_applied) {
    status("import-review-status", "Пакет уже применён.");
  } else if (batch.version === previousVersion) {
    state.conflict = true;
    status("import-review-status", "Данные справочника могли измениться. Нажмите «Проверить записи», чтобы обновить сравнение.", "error");
  } else {
    status("import-review-status", "Открыт актуальный предпросмотр. Проверьте его перед применением.");
  }
}));

$("import-apply").addEventListener("click", () => {
  if ($("import-apply").disabled) return;
  interact("import-review-status", async () => {
    status("import-review-status", "Применяем проверенный пакет…");
    const result = await json(`${BASE}/${state.batch.id}/apply`, "POST", state.batch.confirmation);
    renderBatch({...state.batch, is_applied: true, confirmation: null});
    status("import-review-status",
      `Пакет применён. Создано: ${result.created}, обновлено: ${result.updated}, пропущено: ${result.skipped}.`);
  });
});

async function start() {
  if (!startTelegram()) {
    status("import-start", "Открой управление через меню бота в Telegram.");
    return;
  }
  try {
    await apiRequest("/app/admin/catalog/item/fields");
    $("import-start").hidden = true;
    $("import-workspace").hidden = false;
  } catch (error) {
    status("import-start", error.status === 403 ? "Импорт доступен только суперадминистраторам." : error.message, "error");
  }
}

guardDraftNavigation(
  () => Boolean(state.sourceChanged ? $("import-text").value.trim() : state.batch && !state.batch.is_applied),
  "Пакет ещё не применён. После перехода эту проверку нужно будет выполнить заново.",
);
start();
