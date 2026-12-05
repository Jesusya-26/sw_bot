/** Prepare, review, discard, and export draft changes to the player's dossier. */
import {button, dateLabel, display, empty, field, node, routeLink} from "./player-ui.js";
import {confirmAction} from "./app-confirmation.js";
import {mountFilePicker} from "./app-file-picker.js";
import {
  clearDossierProfile, discardDossierProfile, dossierProfileDraft, hasDossierProfileDraft, postUrls,
} from "./player-forms.js";
import {clearDossierSections, discardDossierSections, dossierSectionDrafts} from "./player-section-editor.js";
import {reviewNotifications} from "./review-notifications.js";

const sectionLabels = {
  overview: "Основная информация",
  equipment: "Кошелёк и снаряжение",
  combat: "Боевые техники",
  social: "Социальные техники",
  stats: "Статы",
  features: "Особенности",
  statistics: "Статистика",
  genomes: "Стадии способностей",
};
const rawDrafts = new Map();
const targetDrafts = new Map();
const attempts = new Map();

/** Detect unsaved edits to raw dossier text or its accompanying reason for navigation guards. */
export function hasRawDossierDrafts() {
  return [...rawDrafts.values()].some((draft) => draft.text !== draft.base || draft.reason.trim());
}

/** Count sections with staged changes, including the profile editor. */
export function dossierDraftCount(characterId) {
  return dossierSectionDrafts(characterId).length + Number(hasDossierProfileDraft(characterId));
}

/** Let the player send an export in the chosen format to the bot's private chat. */
export function dossierExport(context) {
  const area = node("div", "", "dossier-export");
  const open = button("Экспорт");
  open.setAttribute("aria-haspopup", "dialog");
  const dialog = node("dialog", "", "dossier-export-menu");
  const title = node("h2", "Отправить досье в чат");
  title.id = "dossier-export-title";
  dialog.setAttribute("aria-labelledby", title.id);
  const close = button("Закрыть");
  close.addEventListener("click", () => dialog.close());
  open.addEventListener("click", () => dialog.showModal());
  const controls = node("div", "", "dossier-export-formats");
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  for (const format of ["pdf", "docx", "txt"]) {
    const control = button(format.toUpperCase());
    control.addEventListener("click", async () => {
      for (const option of controls.children) option.disabled = true;
      status.textContent = "Отправляем файл…";
      try {
        await context.request("/dossier/export/" + format + "/send", {method: "POST"});
        if (!context.active()) return;
        status.textContent = format.toUpperCase() + " отправлен в личный чат с ботом.";
        dialog.dataset.sent = format;
      } catch (failure) {
        if (context.active() && !context.handleAuth(failure)) status.textContent = failure.message;
      } finally {
        for (const option of controls.children) option.disabled = false;
      }
    });
    controls.append(control);
  }
  const actions = node("div", "", "player-form-actions");
  actions.append(close);
  dialog.append(title, node("p", "Выбери формат. Файл придёт сообщением от бота.", "player-muted"), controls, status, actions);
  area.append(open, dialog);
  return area;
}

/** Confirm clearing all staged sections for a character and return the player to the dossier. */
export function discardDossierDraft(context, characterId) {
  const area = node("div", "", "dossier-discard");
  const clear = button("Очистить черновик");
  const error = node("p", "", "player-form-error");
  error.setAttribute("role", "alert");
  clear.addEventListener("click", async () => {
    if (!await confirmAction({
      title: "Очистить черновик заявки?",
      description: "Правки во всех разделах черновика будут удалены. Утверждённое досье и отправленные заявки сохранятся.",
      confirmLabel: "Очистить черновик",
    }) || !context.active()) return;
    clear.disabled = true;
    error.textContent = "";
    try {
      await discardDossierProfile(context, characterId);
      discardDossierSections(characterId);
      attempts.delete(characterId + ":changes:");
      if (context.active()) context.navigate("dossier");
    } catch (failure) {
      if (context.active() && !context.handleAuth(failure)) error.textContent = failure.message;
    } finally {
      clear.disabled = false;
    }
  });
  area.append(clear, error);
  return area;
}

function reviewedChanges(changes) {
  const groups = new Map();
  for (const change of changes) {
    const section = change.section || "Изменения";
    if (!groups.has(section)) groups.set(section, []);
    groups.get(section).push(change);
  }
  const fragment = document.createDocumentFragment();
  for (const [section, entries] of groups) {
    const group = node("section", "", "dossier-proposal-group");
    group.append(node("h3", section));
    for (const {label, before, after} of entries) {
      const row = node("article", "", "dossier-proposal-change");
      if (label !== section) row.append(node("h4", label));
      const values = node("dl", "", "dossier-proposal-values");
      for (const [caption, value] of [["Было", before], ["Станет", after]]) {
        const pair = node("div");
        pair.append(node("dt", caption), node("dd", display(value, true)));
        values.append(pair);
      }
      row.append(values);
      group.append(row);
    }
    fragment.append(group);
  }
  return fragment;
}

function dossierPostSource(context) {
  const element = node("div", "", "player-stack");
  element.hidden = true;
  const select = node("select");
  select.name = "basis_post_id";
  select.append(new Option("Без поста", ""));
  const hint = node("p", "", "player-muted");
  hint.setAttribute("role", "status");
  const more = button("Показать более ранние посты");
  more.hidden = true;
  const additions = node("details", "", "dossier-post-additions");
  const urls = node("textarea");
  urls.rows = 3;
  urls.maxLength = 20500;
  urls.spellcheck = false;
  urls.name = "post_urls";
  const type = node("select");
  type.append(new Option("Соло", "solo"), new Option("Совместный", "co_role"));
  const fields = node("div", "", "player-stack");
  fields.append(field("Ссылки на посты", urls, "Одна ссылка на строку. Посты и правки проверят в этой заявке."), field("Тип новых постов", type));
  additions.append(node("summary", "Приложить новые посты"), fields);
  element.append(field("Пост-основание", select, "Выбери ранее одобренный пост, если он относится к правкам."), hint, more, additions);
  let cursor = null;
  let loaded = false;
  let loading = false;

  async function load() {
    if (loading) return;
    loading = more.disabled = true;
    hint.textContent = "Загружаем одобренные посты…";
    try {
      const {items, next_before: next} = await context.json(
        "/dossier/post-sources" + (cursor ? "?before=" + encodeURIComponent(cursor) : ""),
      );
      if (!context.active()) return;
      for (const post of items) {
        const label = [post.purpose, dateLabel(post.posted_at), post.url].filter(Boolean).join(" · ");
        select.append(new Option(label, post.id));
      }
      cursor = next;
      loaded = true;
      more.hidden = !cursor;
      more.textContent = "Показать более ранние посты";
      hint.textContent = select.options.length === 1 ? "Здесь появятся посты после одобрения." : "";
      select.disabled = select.options.length === 1;
    } catch (failure) {
      if (context.active() && !context.handleAuth(failure)) {
        hint.textContent = failure.message;
        more.textContent = "Повторить загрузку постов";
        more.hidden = false;
      }
    } finally {
      loading = more.disabled = false;
    }
  }
  more.addEventListener("click", load);
  return {
    element,
    arguments() { return {basis_post_id: select.value || null, post_urls: postUrls(urls.value), post_type: type.value}; },
    show() { element.hidden = false; if (!loaded) load(); },
  };
}

function proposalPanel(context, character, mode, read, finish) {
  const panel = node("section", "", "dossier-proposal");
  const controls = node("div", "", "player-form-actions");
  const primary = context.admin ? "dossier-inline-primary" : "player-primary";
  const check = button("Проверить изменения", primary);
  const submit = button("Подтвердить и отправить", primary);
  submit.hidden = true;
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  const error = node("p", "", "player-form-error");
  error.setAttribute("role", "alert");
  const results = node("div", "", "dossier-proposal-results");
  const notifications = reviewNotifications(context, character.id);
  notifications.element.hidden = true;
  const source = context.admin ? null : dossierPostSource(context);
  controls.append(check, submit);
  panel.append(status, error, results);
  if (source) panel.append(source.element);
  panel.append(notifications.element, controls);
  let generation = 0;
  let reviewed = null;
  let busy = false;
  let available = true;

  function reset() {
    generation += 1;
    reviewed = null;
    results.replaceChildren();
    if (source) source.element.hidden = true;
    notifications.element.hidden = submit.hidden = true;
    status.textContent = error.textContent = "";
  }

  function update() {
    check.disabled = busy || !available;
    submit.disabled = busy || !reviewed || !available;
  }

  function failureMessage(failure) {
    if (context.active() && !context.handleAuth(failure)) {
      error.textContent = failure.message;
      if (failure.fields) error.textContent = "Проверь значения в изменённых разделах. Подсказки появятся рядом с полями.";
    }
  }

  check.addEventListener("click", async () => {
    if (busy || !available) return;
    reset();
    const version = generation;
    busy = true;
    update();
    status.textContent = "Проверяем изменения…";
    try {
      const patch = read();
      const attempt = (context.admin ? "admin:" : "") + character.id + ":" + mode + ":" + (patch.section || "");
      const signature = JSON.stringify(patch);
      if (attempts.get(attempt)?.signature !== signature) {
        attempts.set(attempt, {signature, key: crypto.randomUUID()});
      }
      const body = {...patch, character_id: character.id, submission_key: attempts.get(attempt).key};
      const result = await context.json("/dossier/" + mode + "/preview", {method: "POST", body: JSON.stringify(body)});
      if (!context.active() || version !== generation) return;
      status.textContent = result.changes.length ? "Проверь изменения перед отправкой." : "В заявке пока нет изменений.";
      if (!result.changes.length) return;
      reviewed = {body, proof: result.proof, attempt};
      results.append(reviewedChanges(result.changes));
      source?.show();
      notifications.element.hidden = submit.hidden = false;
    } catch (failure) {
      if (version === generation) {
        status.textContent = "";
        failureMessage(failure);
      }
    } finally {
      busy = false;
      update();
    }
  });

  submit.addEventListener("click", async () => {
    if (!reviewed || busy) return;
    const recipients = notifications.selection();
    if (recipients?.length === 0) return;
    const {body, proof, attempt} = reviewed;
    busy = true;
    update();
    status.textContent = "Отправляем заявку…";
    error.textContent = "";
    try {
      const result = await context.json("/dossier/" + mode + "/submit", {
        method: "POST", body: JSON.stringify({...body, proof, notification_recipients: recipients, ...source?.arguments()}),
      });
      finish(body);
      attempts.delete(attempt);
      if (context.active()) {
        if (context.admin) context.onCompleted(result.request);
        else context.navigate("requests/" + result.request.id);
      }
    } catch (failure) {
      if (failure.status === 409) reset();
      status.textContent = "";
      failureMessage(failure);
    } finally {
      busy = false;
      update();
    }
  });
  return {panel, reset, ready(value) { available = value; update(); }};
}

/** Combine staged section edits into one preview and submission for moderation. */
export function mountDossierReview(context, character) {
  context.setTitle("Заявка на изменение досье");
  const drafts = dossierSectionDrafts(character.id);
  const profile = hasDossierProfileDraft(character.id);
  if (!drafts.length && !profile) {
    empty(context.content, "Открой нужные разделы досье и внеси правки. Здесь можно будет отправить их одной заявкой.");
    return;
  }
  const card = node("section", "", "player-card dossier-work-card");
  const list = node("ul", "", "dossier-draft-sections");
  for (const section of [...(profile ? ["overview"] : []), ...drafts.map((draft) => draft.section)]) {
    const item = node("li");
    item.append(routeLink(sectionLabels[section], "dossier/" + section));
    list.append(item);
  }
  const reason = node("textarea");
  reason.rows = 2;
  reason.maxLength = 2000;
  const review = proposalPanel(context, character, "changes", () => {
    const updated = dossierSectionDrafts(character.id);
    const invalid = updated.find(({errors}) => Object.keys(errors).length);
    if (invalid) throw new Error("Проверь поля в разделе «" + sectionLabels[invalid.section] + "».");
    return {
      sections: Object.fromEntries(updated.map(({section, payload}) => [section, payload])),
      profile: dossierProfileDraft(character.id),
      reason: reason.value.trim(),
    };
  }, (body) => {
    clearDossierSections(character.id, body.sections);
    clearDossierProfile(character.id, body.profile);
  });
  reason.addEventListener("input", review.reset);
  card.append(node("h2", "Разделы в заявке"), list, field("Общий комментарий", reason), review.panel,
    discardDossierDraft(context, character.id));
  context.content.append(card);
}

function adminTextEditor(title) {
  const panel = node("section", "", "dossier-inline dossier-work-card admin-dossier-text-editor");
  const heading = node("h2", title);
  heading.tabIndex = -1;
  panel.append(heading);
  return panel;
}

/** Keep editable raw dossier text scoped to the current character and selected section. */
export function mountRawDossier(context, character, initialSection = "all") {
  const title = "Текстовое редактирование досье";
  if (!context.admin) context.setTitle(title);
  const card = context.admin ? adminTextEditor(title + " (RAW)") : node("section", "", "player-card dossier-work-card");
  const scope = node("select");
  scope.append(new Option("Всё досье", "all"));
  for (const [key, label] of Object.entries(sectionLabels)) {
    if (key !== "genomes") scope.append(new Option(label, key));
  }
  scope.value = [...scope.options].some(({value}) => value === initialSection) ? initialSection : "all";
  const reload = button("Загрузить актуальный текст");
  const clear = button("Отменить правки");
  clear.disabled = true;
  const tools = node("div", "", "player-form-actions");
  tools.append(reload, clear);
  const top = node("div", "", "dossier-raw-toolbar");
  top.append(field("Что редактировать", scope), tools);
  const input = node("textarea", "", "dossier-raw-text");
  input.rows = 20;
  input.maxLength = 250000;
  input.spellcheck = false;
  const reason = node("textarea");
  reason.rows = 2;
  reason.maxLength = 2000;
  const notice = node("p", "", "player-notice");
  notice.setAttribute("role", "status");
  let generation = 0;
  let draft;
  const draftKey = (section) => (context.admin ? "admin:" : "") + character.id + ":" + section;
  const review = proposalPanel(context, character, "raw", () => ({
    section: scope.value, revision: draft.revision, text: draft.text, reason: draft.reason.trim(),
  }), (body) => {
    const key = draftKey(body.section);
    if (rawDrafts.get(key)?.text === body.text && rawDrafts.get(key)?.reason.trim() === body.reason) {
      rawDrafts.delete(key);
    }
  });
  async function load(refresh = false) {
    const id = ++generation;
    const key = draftKey(scope.value);
    review.reset();
    review.ready(false);
    input.disabled = reason.disabled = reload.disabled = clear.disabled = true;
    notice.textContent = "Загружаем текст…";
    try {
      let loaded = !refresh && rawDrafts.get(key);
      if (!loaded) {
        const result = await context.json("/dossier/raw?section=" + encodeURIComponent(scope.value));
        if (!context.active() || id !== generation) return;
        if (result.character_id !== character.id) {
          throw new Error(context.admin ? "Редактор открыт для другого персонажа."
            : "Активный персонаж изменился. Открой его досье.");
        }
        loaded = {base: result.text, text: result.text, reason: "", revision: result.revision};
        rawDrafts.set(key, loaded);
      }
      draft = loaded;
      input.value = draft.text;
      reason.value = draft.reason;
      notice.textContent = "";
      input.disabled = reason.disabled = false;
      clear.disabled = draft.text === draft.base && !draft.reason.trim();
      review.ready(draft.text !== draft.base);
    } catch (failure) {
      if (id === generation && context.active() && !context.handleAuth(failure)) notice.textContent = failure.message;
    } finally {
      if (id === generation) reload.disabled = false;
    }
  }
  scope.addEventListener("change", () => { input.value = reason.value = ""; load(); });
  reload.addEventListener("click", async () => {
    if (draft && !input.disabled && (draft.text !== draft.base || draft.reason.trim())
        && !await confirmAction({
          title: "Загрузить актуальный текст?",
          description: "Текущие правки и комментарий в черновике этого раздела будут сброшены.",
          confirmLabel: "Загрузить текст",
        })) return;
    if (context.active()) load(true);
  });
  input.addEventListener("input", () => {
    draft.text = input.value;
    review.reset();
    review.ready(input.value !== draft.base);
    clear.disabled = draft.text === draft.base && !draft.reason.trim();
  });
  reason.addEventListener("input", () => {
    draft.reason = reason.value;
    review.reset();
    clear.disabled = draft.text === draft.base && !draft.reason.trim();
  });
  clear.addEventListener("click", async () => {
    if (!await confirmAction({
      title: "Сбросить правки в тексте?",
      description: "В этом разделе восстановится исходный текст, а комментарий к правкам будет очищен.",
      confirmLabel: "Сбросить правки",
    }) || !context.active()) return;
    draft.text = input.value = draft.base;
    draft.reason = reason.value = "";
    review.reset();
    review.ready(false);
    clear.disabled = true;
  });
  card.append(
    top,
    notice,
    field("Текст досье", input, "Меняй значения, сохраняя заголовки и формат строк. Недоступные правки будут отмечены при проверке."),
    field("Комментарий к заявке", reason),
    review.panel,
  );
  context.content.append(card);
  load();
}

/** Import one desired dossier from pasted text or an uploaded text-layer document. */
export function mountTargetDossier(context, character) {
  const editor = adminTextEditor("Целевое досье");
  const input = node("textarea", "", "dossier-target-text");
  input.rows = 9;
  input.maxLength = 250000;
  input.spellcheck = false;
  const reason = node("textarea");
  reason.rows = 2;
  reason.maxLength = 2000;
  const upload = node("input");
  upload.type = "file";
  upload.accept = ".txt,.docx,.pdf";
  const file = field("Файл досье", upload, "TXT, DOCX или PDF с текстовым слоем, до 10 МиБ.");
  mountFilePicker(upload);
  const download = button("Скачать шаблон TXT");
  const toolbar = node("div", "", "player-form-actions");
  toolbar.append(download);
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  const error = node("p", "", "player-form-error");
  error.setAttribute("role", "alert");
  const draft = targetDrafts.get(character.id);
  input.value = draft?.text ?? "";
  reason.value = draft?.reason ?? "";
  const review = proposalPanel(context, character, "target", () => ({
    text: input.value, reason: reason.value.trim(),
  }), (body) => {
    if (body.text === input.value && body.reason === reason.value.trim()) targetDrafts.delete(character.id);
  });
  function update() {
    targetDrafts.set(character.id, {text: input.value, reason: reason.value});
    review.reset();
    review.ready(Boolean(input.value.trim()));
  }
  input.addEventListener("input", update);
  reason.addEventListener("input", update);
  review.ready(Boolean(input.value.trim()));

  upload.addEventListener("change", async () => {
    const selected = upload.files[0];
    if (!selected) return;
    error.textContent = "";
    if (selected.size > 10 * 1024 * 1024) {
      error.textContent = "Выбери файл размером до 10 МиБ.";
      return;
    }
    upload.disabled = input.disabled = reason.disabled = true;
    review.reset();
    review.ready(false);
    status.textContent = "Читаем файл…";
    try {
      const result = await context.json("/dossier/target/extract?filename=" + encodeURIComponent(selected.name), {
        method: "POST", body: selected,
      });
      if (!context.active()) return;
      if (result.text.length > input.maxLength) throw new Error("Сократи текст досье до 250 000 знаков.");
      input.value = result.text;
    } catch (failure) {
      if (context.active() && !context.handleAuth(failure)) error.textContent = failure.message;
    } finally {
      if (context.active()) {
        status.textContent = "";
        upload.disabled = input.disabled = reason.disabled = false;
        update();
      }
    }
  });
  download.addEventListener("click", async () => {
    download.disabled = true;
    error.textContent = "";
    try {
      const {character_id: id, text} = await context.json("/dossier/target");
      if (!context.active()) return;
      if (id !== character.id) throw new Error("Редактор открыт для другого персонажа.");
      const url = URL.createObjectURL(new Blob([text], {type: "text/plain;charset=utf-8"}));
      const link = node("a");
      link.href = url;
      link.download = "dossier-target-" + character.id + ".txt";
      editor.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) {
      if (context.active() && !context.handleAuth(failure)) error.textContent = failure.message;
    } finally {
      download.disabled = false;
    }
  });
  editor.append(toolbar, file, status, error, field("Текст целевого досье", input),
    field("Комментарий к заявке", reason), review.panel);
  context.content.append(editor);
}
