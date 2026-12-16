/** Manage SHINOBIPASS publications with ordinary web forms. */
const endpoint = "/app/admin/publications";
const pageSize = 10;
const dateFormat = new Intl.DateTimeFormat("ru-RU", {dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Moscow"});
const kindNames = {exclusive: "Эксклюзив", early_access: "Ранний доступ"};

function node(tag, text = "", className) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(text, onClick, className = "admin-control") {
  const control = node("button", text, className);
  control.type = "button";
  if (onClick) control.addEventListener("click", onClick);
  return control;
}

function toolbar(...controls) {
  const actions = node("div", "", "admin-pass-toolbar");
  actions.append(...controls);
  return actions;
}

function feedback(message = "", error = false) {
  const result = node("p", message, "admin-pass-feedback");
  result.setAttribute("role", error ? "alert" : "status");
  result.hidden = !message;
  return result;
}

function field(title, control, hintText) {
  const label = node("label", "", "admin-pass-field");
  label.append(node("span", title), control);
  if (hintText) {
    const hint = node("small", hintText);
    hint.id = "admin-pass-" + control.name + "-hint";
    control.setAttribute("aria-describedby", hint.id);
    label.append(hint);
  }
  return label;
}

const audiences = {pass: "SHINOBIPASS", admins: "Администраторы", all: "Все игроки"};
const pending = entry => entry.publish_at && Date.parse(entry.publish_at) > Date.now();

function badge(entry) {
  return node("span", (pending(entry) ? "По таймеру · " : "") + (entry.released_at ? "Все игроки" : audiences[entry.audience || "pass"]), "admin-pass-badge");
}

function dateLabel(date, label) {
  const time = node("time", label + " " + dateFormat.format(new Date(date)));
  time.dateTime = date;
  return time;
}

const marks = {bold: ["Жирный", "strong"], italic: ["Курсив", "em"], underline: ["Подчеркнуть", "u"],
  strikethrough: ["Зачеркнуть", "s"], spoiler: ["Спойлер", "mark"], code: ["Код", "code"], text_link: ["Ссылка", "a"]};

function richText(value, spans, base) {
  const box = node("p", "", "admin-pass-body");
  const edges = new Set([0, value.length]);
  for (const {offset, length} of spans) {
    for (const pos of [offset - base, offset + length - base]) if (pos > 0 && pos < value.length) edges.add(pos);
  }
  let start = 0;
  for (const end of [...edges].sort((a, b) => a - b).slice(1)) {
    let piece = document.createTextNode(value.slice(start, end));
    for (const span of spans) {
      if (!Object.hasOwn(marks, span.type) || span.offset > start + base || span.offset + span.length < end + base) continue;
      const wrap = node(marks[span.type][1]);
      if (span.type === "text_link" && /^https?:\/\//i.test(span.url)) {
        wrap.href = span.url;
        wrap.rel = "noopener noreferrer";
        wrap.target = "_blank";
      }
      if (span.type === "spoiler") wrap.title = "Спойлер";
      wrap.append(piece);
      piece = wrap;
    }
    box.append(piece);
    start = end;
  }
  return box;
}

function formatting(input) {
  const bar = toolbar();
  const sample = node("div", "", "admin-pass-sample");
  const hint = feedback();
  const link = node("input");
  link.type = "url";
  link.name = "url";
  link.placeholder = "https://…";
  const linkRow = node("div", "", "admin-pass-field");
  linkRow.append(field("Адрес ссылки", link), button("Применить ссылку", () => {
    if (!/^https?:\/\//i.test(link.value) || !link.reportValidity()) {
      hint.textContent = "Введите полный HTTP или HTTPS адрес.";
      hint.hidden = false;
      return;
    }
    toggle("text_link", link.value);
  }));
  let spans = [];
  let previous = "";
  function refresh() {
    hint.hidden = linkRow.hidden = true;
    link.value = "";
    sample.hidden = !spans.length;
    sample.replaceChildren(node("small", "Оформление текста"), richText(input.value, spans, 0));
  }
  function toggle(type, url) {
    const start = input.selectionStart, end = input.selectionEnd;
    if (start === end) {
      hint.textContent = "Сначала выделите текст.";
      hint.hidden = false;
      return;
    }
    const same = spans.find(s => s.type === type && s.offset === start && s.length === end - start);
    if (same) spans = spans.filter(s => s !== same);
    else if (type === "clear") spans = spans.filter(s => s.offset >= end || s.offset + s.length <= start);
    else if (spans.some(s => {
      const left = s.offset, right = s.offset + s.length;
      return left < end && start < right && (type === "code" || s.type === "code" || type === s.type ||
        (left < start && right < end) || (start < left && end < right));
    })) {
      hint.textContent = "Снимите пересекающееся оформление или выделите фрагмент целиком.";
      hint.hidden = false;
      return;
    } else if (type === "text_link" && !url) {
      linkRow.hidden = false;
      link.focus();
      return;
    } else {
      spans.push({type, offset: start, length: end - start, url});
      spans.sort((a, b) => a.offset - b.offset || b.length - a.length);
    }
    refresh();
    input.focus();
    input.setSelectionRange(start, end);
  }
  input.addEventListener("input", () => {
    const value = input.value;
    let left = 0, right = previous.length;
    const delta = value.length - previous.length;
    while (left < Math.min(previous.length, value.length) && previous[left] === value[left]) left++;
    while (right > left && right + delta > left && previous[right - 1] === value[right + delta - 1]) right--;
    spans = spans.flatMap(s => {
      const end = s.offset + s.length;
      if (end <= left) return [s];
      if (s.offset >= right) return [{...s, offset: s.offset + delta}];
      if (s.offset >= left && end <= right) return [];
      const offset = Math.min(s.offset, left);
      return [{...s, offset, length: Math.max(right, end) + delta - offset}];
    });
    previous = value;
    refresh();
  });
  for (const [type, [label]] of Object.entries(marks)) {
    bar.append(button(label, () => toggle(type)));
  }
  bar.append(button("Снять оформление", () => toggle("clear")), linkRow, hint);
  refresh();
  return {bar, sample, spans: base => spans.map(s => ({...s, offset: s.offset + base}))};
}

export function mountPassContent(root, request) {
  const workspace = node("section", "", "admin-pass-content");
  workspace.setAttribute("aria-label", "Публикации SHINOBIPASS");
  root.append(workspace);
  let offset = 0;

  function show(view, focus) {
    workspace.replaceChildren(view);
    if (focus) {
      const heading = view.querySelector("h2");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus({preventScroll: true});
      }
    }
  }

  function loading(title) {
    const shell = node("div", "", "admin-pass-surface");
    const status = node("p", title, "admin-pass-placeholder");
    status.setAttribute("role", "status");
    shell.append(status);
    show(shell);
  }

  function loadError(failure, retry, goBack) {
    const shell = node("div", "", "admin-pass-surface");
    shell.append(feedback(failure.message, true), toolbar(
      button("Повторить", retry, "admin-primary"),
      ...(goBack ? [button("К публикациям", goBack)] : []),
    ));
    show(shell);
  }

  async function showList({notice = "", moveFocus = false} = {}) {
    loading("Загружаем публикации…");
    try {
      const result = await (await request(endpoint + "?offset=" + offset)).json();
      if (!workspace.isConnected) return;
      if (!result.items.length && offset > 0) {
        offset -= pageSize;
        await showList({notice, moveFocus});
        return;
      }
      const panel = node("div", "", "admin-pass-surface");
      const bar = node("header", "", "admin-pass-header");
      const create = button("Создать публикацию", showEditor, "admin-primary");
      create.dataset.passCreate = "";
      bar.append(node("h2", "Публикации"), create);
      panel.append(bar, feedback(notice));
      const entries = node("ul", "", "admin-pass-list");
      for (const entry of result.items) {
        const row = node("li");
        const open = button("", () => showDetail(entry.id, {moveFocus: true}), "admin-pass-row");
        open.dataset.passPublication = entry.kind;
        const identity = node("span", "", "admin-pass-identity");
        identity.append(node("strong", entry.title), node("span", kindNames[entry.kind], "admin-pass-muted"));
        open.append(identity, badge(entry));
        row.append(open);
        entries.append(row);
      }
      if (entries.childElementCount) panel.append(entries);
      else panel.append(node("p", "Публикаций пока нет. Создайте эксклюзивный пост или анонс раннего доступа.", "admin-pass-placeholder"));
      if (offset > 0 || result.has_next) {
        const pager = toolbar();
        pager.classList.add("admin-pass-pager");
        const previous = button("Назад", () => {
          offset -= pageSize;
          showList({moveFocus: true});
        });
        const next = button("Далее", () => {
          offset += pageSize;
          showList({moveFocus: true});
        });
        previous.disabled = offset === 0;
        next.disabled = !result.has_next;
        pager.append(previous, node("span", "Страница " + (offset / pageSize + 1)), next);
        panel.append(pager);
      }
      show(panel, moveFocus);
    } catch (failure) {
      if (workspace.isConnected) loadError(failure, () => showList());
    }
  }

  function publicationMeta(entry) {
    const meta = node("div", "", "admin-pass-meta");
    meta.append(node("span", kindNames[entry.kind]), badge(entry));
    if (entry.publish_at) meta.append(dateLabel(entry.publish_at, pending(entry) ? "По таймеру (МСК)" : "Опубликовано (МСК)"));
    else if (entry.created_at) meta.append(dateLabel(entry.created_at, "Опубликовано (МСК)"));
    if (entry.released_at) meta.append(dateLabel(entry.released_at, "Открыто для всех"));
    return meta;
  }

  function publicationBody(entry) {
    const content = node("div", "", "admin-pass-copy");
    if (entry.feature_key) {
      const feature = node("p", "Ключ возможности ", "admin-pass-muted");
      feature.append(node("code", entry.feature_key));
      content.append(feature);
    }
    content.append(richText(entry.body, entry.entities || [], entry.title.length + 1));
    return content;
  }

  function detailView(entry, notice, moveFocus) {
    const panel = node("article", "", "admin-pass-surface admin-pass-detail");
    const back = button("К публикациям", () => showList({moveFocus: true}));
    const controls = toolbar();
    const confirmation = node("div");
    if (entry.kind === "early_access" && !entry.released_at && entry.audience !== "all" && !pending(entry)) {
      const release = button("Открыть доступ всем", () => confirmChange("release"), "admin-primary");
      release.dataset.passAction = "release";
      controls.append(release);
    }
    const remove = button(pending(entry) ? "Отменить публикацию" : "Снять с публикации", () => confirmChange("remove"), "admin-control admin-pass-danger");
    remove.dataset.passAction = "remove";
    controls.append(remove);
    panel.append(toolbar(back), node("h2", entry.title), publicationMeta(entry), feedback(notice),
      publicationBody(entry), controls, confirmation);
    show(panel, moveFocus);

    function confirmChange(action) {
      const release = action === "release";
      const prompt = node("section", "", "admin-pass-confirm");
      const heading = node("h3", release ? "Открыть доступ всем?" : "Снять с публикации?");
      const hint = node("p", release
        ? "Возможность откроется всем. Анонс получат игроки, которым его ещё не отправляли."
        : (entry.feature_key ? "Публикация исчезнет из списка, а доступ к связанной возможности будет закрыт."
          : "Публикация исчезнет из списка."));
      const message = feedback();
      const cancel = button("Отмена", () => {
        confirmation.replaceChildren();
        controls.hidden = false;
        (release ? controls.firstElementChild : remove).focus();
      });
      const apply = button(release ? "Открыть доступ" : "Снять публикацию", async () => {
        for (const control of [apply, cancel, back]) control.disabled = true;
        message.textContent = "Сохраняем изменения…";
        message.setAttribute("role", "status");
        message.hidden = false;
        try {
          await request(endpoint + "/" + entry.id + (release ? "/release" : ""), {
            method: release ? "POST" : "DELETE",
          });
          if (!workspace.isConnected) return;
          if (release) showDetail(entry.id, {notice: "Доступ открыт для всех.", moveFocus: true});
          else showList({notice: "Публикация снята.", moveFocus: true});
        } catch (failure) {
          if (!workspace.isConnected) return;
          message.textContent = failure.message;
          message.setAttribute("role", "alert");
          for (const control of [apply, cancel, back]) control.disabled = false;
        }
      }, release ? "admin-primary" : "admin-control admin-pass-danger");
      apply.dataset.passConfirm = action;
      prompt.append(heading, hint, message, toolbar(apply, cancel));
      controls.hidden = true;
      confirmation.replaceChildren(prompt);
      heading.tabIndex = -1;
      heading.focus();
    }
  }

  async function showDetail(id, {notice = "", moveFocus = false} = {}) {
    loading("Загружаем публикацию…");
    try {
      const entry = await (await request(endpoint + "/" + id)).json();
      if (workspace.isConnected) detailView(entry, notice, moveFocus);
    } catch (failure) {
      if (workspace.isConnected) loadError(failure, () => showDetail(id), () => showList({moveFocus: true}));
    }
  }

  function showEditor() {
    const editor = node("div", "", "admin-pass-surface");
    const form = node("form", "", "admin-pass-form");
    const kind = node("select");
    kind.name = "kind";
    for (const [value, label] of Object.entries(kindNames)) kind.add(new Option(label, value));
    const audience = node("select");
    audience.name = "audience";
    for (const [value, label] of Object.entries(audiences)) audience.add(new Option(label, value));
    const timer = node("input");
    timer.type = "datetime-local";
    timer.name = "publish_at";
    timer.addEventListener("input", () => timer.setCustomValidity(""));
    const title = node("input");
    title.name = "title";
    title.required = true;
    title.maxLength = 160;
    const body = node("textarea");
    body.name = "body";
    body.required = true;
    body.rows = 7;
    body.maxLength = 16_000;
    const key = node("input");
    key.name = "feature_key";
    key.maxLength = 96;
    key.pattern = "[a-z][a-z0-9_.\\-]{0,95}";
    key.autocapitalize = "none";
    key.spellcheck = false;
    const keyField = field("Ключ возможности", key, "Для SWAY введите sway. Другие ключи начинаются со строчной латинской буквы.");
    const typeFields = node("div", "", "admin-pass-fields");
    typeFields.append(field("Тип публикации", kind), keyField,
      field("Кому отправить", audience, "Администраторы также получают материалы SHINOBIPASS."),
      field("Дата и время (МСК)", timer, "Оставьте пустым для отправки после подтверждения."));
    const format = formatting(body);
    function syncKind() {
      const early = kind.value === "early_access";
      key.required = early;
      key.disabled = keyField.hidden = !early;
    }
    kind.addEventListener("change", syncKind);
    syncKind();
    const preview = button("Предпросмотр", null, "admin-primary");
    preview.type = "submit";
    form.append(typeFields, field("Заголовок", title), format.bar, field("Текст", body, "Выделите фрагмент и выберите оформление выше."), format.sample, toolbar(
      preview,
      button("Отмена", () => showList({moveFocus: true})),
    ));
    editor.append(node("h2", "Новая публикация"), form);
    let previous;
    let operationKey;
    for (const control of [title, body]) {
      control.addEventListener("input", () => control.setCustomValidity(""));
    }
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      for (const control of [title, body]) {
        control.setCustomValidity(control.value.trim() ? "" : "Заполните поле.");
      }
      if (!form.reportValidity()) return;
      const publishAt = timer.value ? timer.value + "+03:00" : null;
      if (publishAt && !(Date.parse(publishAt) > Date.now())) {
        timer.setCustomValidity("Выберите будущее время по Москве.");
        timer.reportValidity();
        return;
      }
      const draft = {title: title.value.trim(), body: body.value, audience: audience.value, publish_at: publishAt,
        kind: kind.value, feature_key: key.disabled ? null : key.value};
      draft.entities = format.spans(draft.title.length + 1);
      const serialized = JSON.stringify(draft);
      if (serialized !== previous) operationKey = crypto.randomUUID().replaceAll("-", "");
      previous = serialized;
      showPreview(draft, operationKey, () => {
        show(editor, true);
        title.focus();
      });
    });
    show(editor, true);
  }

  function showPreview(draft, operationKey, edit) {
    const preview = node("article", "", "admin-pass-surface admin-pass-detail admin-pass-preview");
    const message = feedback();
    const editButton = button("Вернуться к редактированию", edit);
    const publish = button(draft.publish_at ? "Запланировать" : "Опубликовать и отправить", async () => {
      publish.disabled = editButton.disabled = true;
      message.textContent = "Публикуем…";
      message.setAttribute("role", "status");
      message.hidden = false;
      try {
        const entry = await (await request(endpoint, {
          method: "POST",
          body: JSON.stringify({...draft, operation_key: operationKey}),
        })).json();
        if (!workspace.isConnected) return;
        offset = 0;
        detailView(entry, pending(entry) ? "Публикация запланирована." : "Материал добавлен в очередь отправки.", true);
      } catch (failure) {
        if (!workspace.isConnected) return;
        message.textContent = failure.message;
        message.setAttribute("role", "alert");
        publish.disabled = editButton.disabled = false;
      }
    }, "admin-primary");
    publish.dataset.passPublish = "";
    preview.append(node("h2", "Предпросмотр"), node("h3", draft.title), publicationMeta(draft),
      publicationBody(draft), message, toolbar(publish, editButton));
    show(preview, true);
  }

  showList();
}
