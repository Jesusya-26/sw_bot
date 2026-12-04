import {button, field, node} from "./player-ui.js";
import {mountFilePicker} from "./app-file-picker.js";

const standard = "admin-control";
const danger = standard + " admin-mission-delete";

/** Manage uploads and downloadable attachments for one character or mission. */
export function mountAdminAttachments(root, apiRequest, {target, id, onClose, onCleanup}) {
  const endpoint = "/app/admin/attachments/" + target + "/" + id;
  const panel = node("section", "", "admin-attachments");
  const header = node("header", "", "admin-detail-header");
  const close = button("Закрыть", standard);
  header.append(node("h3", target === "character" ? "Галерея и файлы" : "Файлы миссии"), close);
  const filter = node("select");
  filter.append(new Option("Все материалы", "all"), new Option("Изображения", "image"), new Option("Файлы", "file"));
  const list = node("ul", "", "admin-attachment-list");
  const message = node("p", "", "admin-muted");
  message.setAttribute("role", "status");
  const next = button("Показать ещё", standard);
  next.hidden = true;
  const upload = node("form", "", "admin-picker-line");
  upload.hidden = true;
  const chooser = node("input");
  chooser.type = "file";
  chooser.required = true;
  const send = button("Загрузить", "admin-primary");
  send.type = "submit";
  upload.append(field("Файл до 10 МБ", chooser), send);
  const filePicker = mountFilePicker(chooser);
  panel.append(header, field("Тип материалов", filter), upload, message, list, next);
  root.append(panel);
  let generation = 0;
  let cursor = 0;
  let uploadKey;
  let updated = false;
  const urls = new Set();
  const cleanup = () => {
    for (const url of urls) URL.revokeObjectURL(url);
    urls.clear();
  };
  onCleanup?.(cleanup);
  close.addEventListener("click", () => {
    cleanup();
    onClose?.(updated);
  });

  function report(text, error = false) {
    message.textContent = text;
    message.setAttribute("role", error ? "alert" : "status");
  }

  async function perform(control, operation) {
    control.disabled = true;
    report("");
    try {
      await operation();
    } catch (failure) {
      if (panel.isConnected) report(failure.message, true);
    } finally {
      if (control.isConnected) control.disabled = false;
    }
  }

  function renderFile(item, manage) {
    const row = node("li", "", "admin-attachment-row");
    const path = endpoint + "/" + item.id;
    if (item.kind === "image") {
      const thumbnail = node("img", "", "admin-attachment-thumb");
      thumbnail.alt = "";
      thumbnail.hidden = true;
      row.append(thumbnail);
      apiRequest(path + "?preview=true").then((response) => response.blob()).then((blob) => {
        if (!thumbnail.isConnected) return;
        const url = URL.createObjectURL(blob);
        urls.add(url);
        thumbnail.src = url;
        thumbnail.hidden = false;
      }).catch(() => {});
    }
    const identity = node("div", "", "admin-attachment-identity");
    identity.append(node("strong", item.name));
    if (item.is_main) identity.append(node("small", "Основной портрет", "admin-muted"));
    const actions = node("div", "", "admin-operation-switch");
    const download = button("Скачать", standard);
    download.addEventListener("click", () => perform(download, async () => {
      const blob = await (await apiRequest(path)).blob();
      if (!panel.isConnected) return;
      const url = URL.createObjectURL(blob);
      const link = node("a");
      link.href = url;
      link.download = item.name;
      panel.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }));
    actions.append(download);
    if (manage) {
      if (target === "character" && item.kind === "image" && !item.is_main) {
        const main = button("Сделать портретом", standard);
        main.addEventListener("click", () => perform(main, async () => {
          await apiRequest(path + "/main", {method: "POST"});
          updated = true;
          await load();
        }));
        actions.append(main);
      }
      const remove = button("Убрать", standard);
      remove.addEventListener("click", () => {
        const confirm = button("Убрать файл", danger);
        const cancel = button("Отмена", standard);
        cancel.addEventListener("click", () => { confirm.replaceWith(remove); cancel.remove(); remove.focus(); });
        confirm.addEventListener("click", () => perform(confirm, async () => {
          cancel.disabled = true;
          try {
            await apiRequest(path, {method: "DELETE"});
            updated = true;
            await load();
          } finally {
            cancel.disabled = false;
          }
        }));
        remove.replaceWith(confirm, cancel);
        cancel.focus();
      });
      actions.append(remove);
    }
    row.append(identity, actions);
    return row;
  }

  async function load(append = false) {
    const current = ++generation;
    if (!append) {
      cursor = 0;
      list.replaceChildren();
      cleanup();
    }
    report("Загружаем файлы…");
    next.disabled = true;
    try {
      const query = new URLSearchParams({kind: filter.value, cursor});
      const data = await (await apiRequest(endpoint + "?" + query)).json();
      if (current !== generation || !panel.isConnected) return;
      list.append(...data.items.map((item) => renderFile(item, data.can_manage)));
      upload.hidden = !data.can_manage;
      cursor = data.next_cursor;
      next.hidden = cursor == null;
      report(list.childElementCount ? "" : "В этой категории пока нет файлов.");
    } catch (failure) {
      if (current === generation && panel.isConnected) report(failure.message, true);
    } finally {
      if (current === generation) next.disabled = false;
    }
  }
  chooser.addEventListener("change", () => { uploadKey = crypto.randomUUID(); });
  upload.addEventListener("submit", (event) => {
    event.preventDefault();
    const file = chooser.files[0];
    if (!file || send.disabled) return;
    if (file.size > 10 * 1024 * 1024) {
      report("Размер файла превышает 10 МБ.", true);
      return;
    }
    perform(send, async () => {
      chooser.disabled = true;
      report("Загружаем файл…");
      try {
        await apiRequest(endpoint, {method: "POST", body: file, headers: {
          "X-Attachment-Name": encodeURIComponent(file.name),
          "X-Submission-Key": uploadKey ??= crypto.randomUUID(),
        }});
        filePicker.clear();
        uploadKey = null;
        updated = true;
        await load();
      } finally {
        chooser.disabled = false;
      }
    });
  });
  filter.addEventListener("change", () => load());
  next.addEventListener("click", () => load(true));
  close.focus({preventScroll: true});
  load();
}
