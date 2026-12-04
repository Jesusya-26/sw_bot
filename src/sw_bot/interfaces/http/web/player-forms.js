/** Maintain the player profile and post forms, including recoverable profile drafts. */
import {apiRequest} from "./telegram.js";
import {button, display, empty, field, formatNumber, node, playerApi, routeLink} from "./player-ui.js";
import {reviewNotifications} from "./review-notifications.js";

const profiles = new Map();
const posts = new Map();
const fields = [
  {name: "name", label: "Имя персонажа", required: true},
  {name: "age", label: "Возраст", integer: true},
  {name: "height_cm", label: "Рост, см", decimal: true},
  {name: "weight_kg", label: "Вес, кг", decimal: true},
  {name: "questionnaire_url", label: "Ссылка на анкету", type: "url", evidence: true},
  {name: "origin_post_urls", label: "Ссылка на пост о происхождении", type: "url", evidence: true},
];

function rawProfile(profile) {
  return Object.fromEntries(fields.map(({name, decimal}) => {
    const value = name === "origin_post_urls" ? profile[name]?.[0] ?? "" : String(profile[name] ?? "");
    return [name, decimal ? formatNumber(value) : value];
  }));
}

function rawChanges(draft) {
  return Object.fromEntries(Object.entries(draft.input).filter(([key, value]) => draft.base[key] !== value));
}

/** Report edits in any profile or post draft mounted in this workspace. */
export function hasFormDrafts() {
  return [...profiles.values()].some((draft) => fields.some(({name}) => draft.input[name] !== draft.base[name]))
    || [...posts.values()].some((draft) => draft.urls || draft.comment);
}

/** Return the validated profile changes for a combined dossier request, when present. */
export function dossierProfileDraft(characterId) {
  const draft = profiles.get("player:" + characterId);
  if (!draft || !Object.keys(rawChanges(draft)).length) return null;
  const body = profileBody(draft, characterId);
  return Object.keys(body.changes).length ? {profile_version: body.profile_version, changes: body.changes} : null;
}

/** Check for profile edits, including input that has not passed field validation. */
export function hasDossierProfileDraft(characterId) {
  const draft = profiles.get("player:" + characterId);
  return Boolean(draft && Object.keys(rawChanges(draft)).length);
}

/** Clear a submitted profile draft only when it still matches the submitted values. */
export function clearDossierProfile(characterId, submitted) {
  const key = "player:" + characterId;
  const draft = profiles.get(key);
  if (!draft || !submitted) return;
  try {
    if (JSON.stringify(dossierProfileDraft(characterId)) !== JSON.stringify(submitted)) return;
  } catch {
    return;
  }
  profiles.delete(key);
  if (draft.saved) void removeSubmittedDraft(draft.saved);
}

/** Remove the server revision first so a failed deletion leaves the local draft available. */
export async function discardDossierProfile(context, characterId) {
  const key = "player:" + characterId;
  const draft = profiles.get(key);
  if (!draft) return;
  if (draft.saved) {
    const {id, revision} = draft.saved;
    await context.request("/profile/draft", {method: "DELETE", body: JSON.stringify({id, revision})});
  }
  profiles.delete(key);
}

function comparableNumber(value) {
  const [integer, fraction = ""] = value.replace(",", ".").split(".");
  const whole = integer.replace(/^0+(?=\d)/, "") || "0";
  const decimals = fraction.replace(/0+$/, "");
  return decimals ? whole + "." + decimals : whole;
}

function profileValue(name, raw) {
  const value = raw.trim();
  if (name === "origin_post_urls") return value ? [value] : [];
  if (name === "age") {
    if (!value) return null;
    const age = Number(value);
    if (!/^\d+$/.test(value) || !Number.isSafeInteger(age) || age >= 2 ** 31) {
      throw new Error("Введи возраст целым неотрицательным числом.");
    }
    return age;
  }
  if (name === "height_cm" || name === "weight_kg") {
    if (!value) return null;
    if (!/^(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(value)) throw new Error("Введи рост и вес числом.");
    return comparableNumber(value);
  }
  return value || null;
}

function profileChanges(draft) {
  const changes = {};
  for (const {name, label, required} of fields) {
    const value = profileValue(name, draft.input[name]);
    if (required && !value) throw new Error("Заполни поле «" + label + "».");
    if (JSON.stringify(value) !== JSON.stringify(profileValue(name, draft.base[name]))) changes[name] = value;
  }
  return changes;
}

function submissionKey(draft, body) {
  const signature = JSON.stringify(body);
  if (draft.attempt?.signature !== signature) {
    draft.attempt = {signature, key: crypto.randomUUID()};
  }
  return draft.attempt.key;
}

function submission(draft, body) {
  return JSON.stringify({...body, submission_key: submissionKey(draft, body)});
}

function profileBody(draft, characterId) {
  return {character_id: characterId, profile_version: draft.version, changes: profileChanges(draft)};
}

function draftBody(draft, characterId) {
  try {
    return profileBody(draft, characterId);
  } catch {
    return {character_id: characterId, profile_version: draft.version, changes: rawChanges(draft)};
  }
}

function restoreProfile(character, saved) {
  const base = rawProfile(character.profile);
  const draft = {base, input: {...base}, version: character.profile_version, saved: null};
  if (saved?.character_id === character.id) {
    for (const spec of fields) {
      if (!Object.hasOwn(saved.changes, spec.name)) continue;
      const value = saved.changes[spec.name];
      draft.input[spec.name] = Array.isArray(value) ? value[0] ?? "" : String(value ?? "");
    }
    draft.version = saved.profile_version;
    draft.saved = saved;
    draft.attempt = {signature: JSON.stringify(draftBody(draft, character.id)), key: saved.submission_key};
  }
  return draft;
}

async function removeSubmittedDraft(saved) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2400);
  try {
    await apiRequest(playerApi + "/profile/draft", {
      method: "DELETE", body: JSON.stringify({id: saved.id, revision: saved.revision}), signal: controller.signal,
    });
  } catch {
    // A successfully submitted request remains valid if the saved copy is stale or unreachable.
  } finally {
    clearTimeout(timer);
  }
}

function createInput(spec, value) {
  const control = node("input");
  control.name = spec.name;
  control.type = spec.type || "text";
  if (spec.required) control.required = true;
  if (spec.integer) control.inputMode = "numeric";
  if (spec.decimal) control.inputMode = "decimal";
  if (spec.name === "name") control.maxLength = 256;
  control.value = spec.decimal ? formatNumber(value) : value;
  return control;
}

function setBusy(form, value) {
  form.setAttribute("aria-busy", String(value));
  for (const control of form.querySelectorAll("input, textarea, select, button")) control.disabled = value;
}

function errorBox() {
  const error = node("p", "", "player-form-error");
  error.setAttribute("role", "alert");
  return error;
}

function diffRows(changes) {
  const list = node("div", "", "player-diff");
  for (const change of changes) {
    const row = node("article");
    row.append(node("h3", change.label));
    const pair = node("dl");
    for (const [label, value] of [["Сейчас", change.before], ["Предложено", change.after]]) {
      const side = node("div");
      const numeric = fields.some((spec) => spec.name === change.field && spec.decimal);
      side.append(node("dt", label), node("dd", display(value, numeric)));
      pair.append(side);
    }
    row.append(pair);
    list.append(row);
  }
  return list;
}

/** Mount the profile editor in either workspace and restore player drafts when available. */
export async function mountProfile(context, loadedCharacter) {
  const admin = context.admin === true;
  const character = loadedCharacter ?? await context.dossier();
  if (!context.active()) return;
  if (!character) {
    empty(context.content, "Редактирование профиля станет доступно после одобрения досье.");
    context.actions.append(routeLink("Мои заявки", "requests", "player-button"));
    return;
  }
  if (!context.inline) context.actions?.append(routeLink("К досье", "dossier", "player-button"));
  const draftKey = (admin ? "admin:" : "player:") + character.id;
  let draftReadError = "";
  if (!profiles.has(draftKey)) {
    let saved = null;
    if (!admin) {
      try {
        saved = (await context.json("/profile/draft")).draft;
      } catch (failure) {
        if (context.handleAuth(failure)) return;
        draftReadError = "Не удалось загрузить сохранённый черновик. Можно продолжить редактирование.";
      }
    }
    if (!context.active()) return;
    profiles.set(draftKey, restoreProfile(character, saved));
  }
  const draft = profiles.get(draftKey);
  const form = node("form", "", context.inline
    ? "dossier-inline dossier-profile-form" : "player-card player-form player-stack");
  form.noValidate = true;
  const personal = node("fieldset");
  personal.append(node("legend", "Персонаж"));
  const stats = node("div", "", "dossier-profile-fields");
  const evidence = node("fieldset");
  evidence.append(node("legend", "Анкета и происхождение"));
  const links = node("div", "", "dossier-profile-links");
  evidence.append(links);
  const controls = {};
  for (const spec of fields) {
    const control = createInput(spec, draft.input[spec.name]);
    controls[spec.name] = control;
    const entry = field(spec.label, control);
    if (spec.name === "name") {
      entry.classList.add("dossier-profile-name");
      stats.append(entry);
    } else if (spec.evidence) links.append(entry);
    else stats.append(entry);
  }
  personal.append(stats);
  const error = errorBox();
  if (context.inline) error.className = "dossier-inline-error";
  const notice = node("p", draftReadError, "player-notice");
  notice.setAttribute("role", "status");
  const previewButton = button("Проверить изменения", context.inline ? "dossier-inline-primary" : "player-primary");
  previewButton.type = "submit";
  const draftButton = button("Сохранить черновик");
  const reloadButton = button("Сверить с текущим профилем");
  const refreshDraft = button("Обновить версию сохранённого черновика");
  const footer = node("div", "", "player-form-actions");
  footer.append(previewButton);
  if (!admin) footer.append(draftButton);
  footer.append(reloadButton);
  if (!admin) footer.append(refreshDraft);
  const preview = node("section", "", "player-preview");
  const previewTitle = node("h2", "Предпросмотр");
  previewTitle.tabIndex = -1;
  preview.hidden = true;
  form.append(personal, evidence, error, notice, footer, preview);
  context.content.append(form);

  let busy = false;
  let stale = draft.version !== character.profile_version;
  let draftConflict = false;
  let previewTimer;
  let previewGeneration = 0;
  const notifications = reviewNotifications({...context, active: () => context.active() && form.isConnected}, character.id);
  const conflictText = "Профиль изменился. Сверь черновик с текущими данными и проверь изменения ещё раз.";

  function showState() {
    setBusy(form, busy);
    reloadButton.hidden = !stale;
    refreshDraft.hidden = !draftConflict;
    previewButton.disabled = busy || stale;
    draftButton.disabled = busy || draftConflict || !Object.keys(rawChanges(draft)).length;
    if (stale && !error.textContent) error.textContent = conflictText;
  }

  async function run(operation, recheckProfile = true) {
    if (busy) return;
    busy = true;
    error.textContent = "";
    showState();
    try {
      await operation();
    } catch (failure) {
      if (context.handleAuth(failure)) return;
      if (failure.status === 409 && recheckProfile) {
        stale = true;
        clearPreview();
        error.textContent = conflictText;
      } else if (failure.status === 409) {
        draftConflict = true;
        error.textContent = "Сохранённый черновик изменился. Можно обновить его версию, сохранив текст на экране.";
      } else {
        error.textContent = failure.message;
      }
    } finally {
      busy = false;
      if (context.active()) showState();
    }
  }

  function clearPreview() {
    clearTimeout(previewTimer);
    previewGeneration++;
    draft.preview = null;
    preview.replaceChildren();
    preview.hidden = true;
  }

  function schedulePreview() {
    if (!context.inline || stale || !Object.keys(rawChanges(draft)).length) return;
    const generation = previewGeneration;
    previewTimer = setTimeout(async () => {
      const active = () => generation === previewGeneration && context.active();
      if (!active()) return;
      try {
        const patch = profileBody(draft, character.id);
        if (!Object.keys(patch.changes).length) return;
        const body = submission(draft, patch);
        const data = await context.json("/profile/preview", {method: "POST", body});
        if (!active()) return;
        draft.preview = {changes: data.changes, body};
        showPreview();
      } catch (failure) {
        if (!active() || context.handleAuth(failure)) return;
        if (failure.status === 409) {
          stale = true;
          error.textContent = conflictText;
          showState();
        } else {
          error.textContent = failure.message;
        }
      }
    }, 300);
  }

  function showPreview(focus = false) {
    if (!draft.preview || stale || !context.active()) return;
    const submit = button("Отправить заявку", context.inline ? "dossier-inline-primary" : "player-primary");
    submit.addEventListener("click", () => {
      const recipients = notifications.selection();
      if (recipients?.length === 0) return;
      run(async () => {
        const command = JSON.parse(draft.preview.body);
        const body = JSON.stringify({...command, notification_recipients: recipients});
        const request = await context.json("/profile/submit", {method: "POST", body});
        if (!context.active()) return;
        const saved = draft.saved;
        profiles.delete(draftKey);
        if (saved?.submission_key === command.submission_key) await removeSubmittedDraft(saved);
        if (!context.active()) return;
        if (context.onCompleted) await context.onCompleted(request);
        else context.navigate("requests/" + request.id);
      });
    });
    const confirmation = node("div", "", "player-form-actions");
    confirmation.append(submit);
    preview.replaceChildren(previewTitle, diffRows(draft.preview.changes), notifications.element, confirmation);
    preview.hidden = false;
    if (focus) previewTitle.focus();
  }

  form.addEventListener("input", ({target}) => {
    if (controls[target.name] !== target) return;
    draft.input[target.name] = target.value;
    context.onDossierDraft?.();
    clearPreview();
    if (!stale) error.textContent = "";
    notice.textContent = "";
    showState();
    schedulePreview();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (stale || busy) return;
    clearPreview();
    run(async () => {
      const patch = profileBody(draft, character.id);
      if (!Object.keys(patch.changes).length) throw new Error("В профиле нет изменений.");
      const body = submission(draft, patch);
      const data = await context.json("/profile/preview", {method: "POST", body});
      if (!context.active()) return;
      draft.preview = {changes: data.changes, body};
      showPreview(true);
    });
  });
  draftButton.addEventListener("click", () => run(async () => {
    const raw = rawChanges(draft);
    const body = {
      id: draft.saved?.id ?? null,
      revision: draft.saved?.revision ?? null,
      character_id: character.id,
      profile_version: draft.version,
      changes: raw,
      submission_key: submissionKey(draft, draftBody(draft, character.id)),
    };
    const result = await context.json("/profile/draft", {method: "PUT", body: JSON.stringify(body)});
    if (!context.active()) return;
    draft.saved = result.draft;
    notice.textContent = "Черновик сохранён.";
  }, false));
  refreshDraft.addEventListener("click", () => run(async () => {
    const saved = (await context.json("/profile/draft")).draft;
    if (!context.active()) return;
    draft.saved = saved?.character_id === character.id ? saved : null;
    draftConflict = false;
    notice.textContent = "Версия обновлена. Введённые поля готовы к сохранению.";
  }, false));
  reloadButton.addEventListener("click", () => run(async () => {
    const current = await context.dossier();
    if (!context.active()) return;
    if (current?.id !== character.id) throw new Error("Активный персонаж сменился. Открой его досье.");
    const base = rawProfile(current.profile);
    for (const {name, decimal} of fields) {
      if (draft.input[name] === draft.base[name]) draft.input[name] = base[name];
      controls[name].value = decimal ? formatNumber(draft.input[name]) : draft.input[name];
    }
    draft.base = base;
    draft.version = current.profile_version;
    stale = false;
    clearPreview();
    error.textContent = "";
    schedulePreview();
  }));
  showState();
  showPreview();
  context.onDossierDraft?.();
  if (!draft.preview) schedulePreview();
}

/** Split pasted post links by line, deduplicate them, and enforce the submission limit. */
export function postUrls(text) {
  const links = text.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
  if (links.length > 20) throw new Error("Добавь до 20 ссылок, по одной на строку.");
  return links;
}

/** Build the post submission form and retain its inputs while the workspace stays open. */
export async function mountPost(context) {
  const character = await context.dossier();
  if (!context.active()) return;
  context.actions.append(routeLink("К заявкам", "requests", "player-button"));
  if (!character) {
    empty(context.content, "Отправить пост можно после одобрения досье.");
    return;
  }
  if (!posts.has(character.id)) posts.set(character.id, {urls: "", type: "solo", purpose: "", comment: ""});
  const draft = posts.get(character.id);
  const form = node("form", "", "player-card player-form player-stack");
  const urls = node("textarea");
  urls.name = "urls";
  urls.rows = 6;
  urls.required = true;
  urls.spellcheck = false;
  urls.maxLength = 20500;
  urls.value = draft.urls;
  const type = node("select");
  type.name = "post_type";
  for (const [value, label] of [["solo", "Соло"], ["co_role", "Совместный"]]) {
    const option = node("option", label);
    option.value = value;
    type.append(option);
  }
  type.value = draft.type;
  const purpose = node("select");
  purpose.name = "purpose";
  purpose.append(new Option("Без указания цели", ""));
  for (const [value, label] of [
    ["stats", "Изменение статов"], ["combat", "Боевая техника"], ["social", "Социальная техника"],
    ["equipment", "Снаряжение и покупки"], ["mission", "Миссия"], ["battle", "Бой"], ["other", "Другое"],
  ]) purpose.append(new Option(label, value));
  purpose.value = draft.purpose;
  const comment = node("textarea");
  comment.rows = 3;
  comment.maxLength = 8000;
  comment.value = draft.comment;
  const error = errorBox();
  const submit = button("Отправить на проверку", "player-primary");
  submit.type = "submit";
  const footer = node("div", "", "player-form-actions");
  footer.append(submit);
  const options = node("div", "", "dossier-profile-links");
  options.append(field("Тип постов", type), field("Цель", purpose));
  form.append(
    field("Ссылки на посты", urls, "Одна ссылка на строку. До 20 постов за раз."), options,
    field("Комментарий к проверке", comment, "Тип, цель и комментарий применяются ко всем ссылкам."), error, footer,
  );
  context.content.append(form);
  form.addEventListener("input", () => {
    Object.assign(draft, {urls: urls.value, type: type.value, purpose: purpose.value, comment: comment.value});
    error.textContent = "";
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    setBusy(form, true);
    error.textContent = "";
    try {
      const links = postUrls(urls.value);
      if (!links.length) throw new Error("Добавь хотя бы одну ссылку.");
      const body = submission(draft, {
        character_id: character.id, urls: links, post_type: type.value, purpose: purpose.value || null,
        ...(comment.value.trim() ? {comment: comment.value.trim()} : {}),
      });
      const {request} = await context.json("/requests/posts", {method: "POST", body});
      posts.delete(character.id);
      if (!context.active()) return;
      const result = node("section", "", "player-card player-stack");
      const title = node("h2", "Заявка на посты отправлена");
      title.tabIndex = -1;
      const actions = node("div", "", "player-actions");
      actions.append(routeLink("Открыть заявку", "requests/" + request.id, "player-button"));
      result.append(title,
        node("p", "Ссылок в заявке: " + links.length + ". После одобрения каждый пост можно указать как основание для правки досье.", "player-muted"),
        actions,
      );
      form.replaceWith(result);
      title.focus();
    } catch (failure) {
      if (!context.handleAuth(failure)) error.textContent = failure.message;
    } finally {
      if (context.active()) setBusy(form, false);
    }
  });
}
