import {button, empty, field, node, routeLink} from "./player-ui.js";
import {mountFilePicker} from "./app-file-picker.js";

const maxUploadBytes = 10 * 1024 * 1024;
const pendingUploads = new Map();

function fileSize(size) {
  if (size < 1024) return size + " Б";
  const unit = size < 1024 ** 2 ? " КиБ" : " МиБ";
  const number = size < 1024 ** 2 ? size / 1024 : size / (1024 ** 2);
  return new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 1}).format(number) + unit;
}

async function downloadAttachment(context, item, control, state) {
  if (control.disabled) return;
  control.disabled = true;
  state.textContent = "Готовим файл…";
  try {
    const response = await context.request("/attachments/" + encodeURIComponent(item.id));
    const blob = await response.blob();
    if (!context.active()) return;
    const url = URL.createObjectURL(new Blob([blob], {type: "application/octet-stream"}));
    const link = node("a");
    link.href = url;
    link.download = item.name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30_000);
    state.textContent = "";
  } catch (failure) {
    if (!context.handleAuth(failure)) state.textContent = failure.message;
  } finally {
    if (context.active()) control.disabled = false;
  }
}

function attachment(context, item, grid) {
  const panel = node("figure", "", "player-card");
  const caption = node("figcaption");
  caption.append(node("strong", item.name));
  const notes = [fileSize(item.size)];
  if (item.is_main) notes.push("Портрет");
  caption.append(node("small", notes.join(" · ")));
  const download = button("Скачать");
  download.setAttribute("aria-label", "Скачать " + item.name);
  const state = node("p", "", "player-file-state");
  state.setAttribute("role", "status");
  download.addEventListener("click", () => downloadAttachment(context, item, download, state));
  caption.append(download, state);
  panel.append(caption);
  if (item.kind === "image") {
    context.image(item.id).then((url) => {
      if (!url) return;
      if (!grid.contains(panel)) {
        context.releaseImage(url);
        return;
      }
      const image = node("img", "", "player-gallery-image");
      image.src = url;
      image.alt = item.name;
      image.decoding = "async";
      panel.prepend(image);
    }).catch((failure) => {
      if (!context.handleAuth(failure)) state.textContent = "Предпросмотр недоступен.";
    });
  }
  return panel;
}

export async function mountGallery(context) {
  const character = await context.dossier();
  if (!context.active()) return;
  context.actions.append(routeLink("К досье", "dossier", "player-button"));
  if (!character) {
    empty(context.content, "Галерея станет доступна после одобрения досье.");
    return;
  }
  const stack = node("div", "", "player-stack");
  const model = node("section", "", "player-gallery-model");
  model.dataset.available = String(character.has_model);
  const mark = node("div", "", "player-model-mark");
  mark.setAttribute("aria-hidden", "true");
  mark.append(node("span"));
  const summary = node("div", "", "player-model-summary");
  summary.append(node("h2", "3D-модель персонажа"));
  if (character.has_model) {
    summary.append(node("p", character.name, "player-muted"));
    model.append(mark, summary, routeLink("Открыть модель", "model", "player-button"));
  } else {
    summary.append(node("p", "Модель пока недоступна. Когда администратор её опубликует, здесь можно будет осмотреть персонажа со всех сторон.", "player-muted"));
    model.append(mark, summary);
  }
  stack.append(model);
  const grid = node("div", "", "player-gallery");
  const more = button("Показать ещё");
  const pagination = node("div", "", "player-pagination");
  pagination.append(more);
  more.hidden = true;
  const file = node("input");
  file.type = "file";
  file.setAttribute("aria-label", "Вложение к досье");
  const picker = field("Вложение к досье", file, "До 10 МиБ на файл.");
  const upload = node("form", "", "player-card player-upload");
  const uploadButton = button("Загрузить файл", "player-primary");
  uploadButton.type = "submit";
  const uploadState = node("p", "", "player-file-state");
  uploadState.setAttribute("role", "status");
  const uploadError = node("p", "", "player-form-error");
  uploadError.setAttribute("role", "alert");
  uploadError.hidden = true;
  upload.append(picker, uploadState, uploadError, uploadButton);
  const filePicker = mountFilePicker(file);
  const listState = node("p", "", "player-notice");
  listState.setAttribute("role", "status");
  const listError = node("p", "", "player-form-error");
  listError.setAttribute("role", "alert");
  listError.hidden = true;
  stack.append(upload, listState, listError, grid, pagination);
  context.content.append(stack);

  let cursor = 0;
  let listLoading = false;
  let uploading = false;

  function updateUpload() {
    file.disabled = uploading;
    const pending = pendingUploads.get(character.id);
    uploadButton.disabled = uploading || !pending;
    filePicker.setName(pending?.file.name);
  }

  async function load() {
    if (listLoading || cursor === null) return;
    listLoading = true;
    more.disabled = true;
    listError.hidden = true;
    listState.textContent = "Загружаем вложения…";
    try {
      const result = await context.json("/attachments?cursor=" + cursor);
      if (!context.active()) return;
      cursor = result.next_cursor;
      grid.append(...result.items.map((item) => attachment(context, item, grid)));
      listState.textContent = grid.childElementCount ? "" : "В галерее пока нет вложений.";
      more.textContent = "Показать ещё";
      more.hidden = cursor === null;
    } catch (failure) {
      if (context.handleAuth(failure)) return;
      listState.textContent = "";
      listError.textContent = failure.message;
      listError.hidden = false;
      more.textContent = "Повторить загрузку";
      more.hidden = false;
    } finally {
      listLoading = false;
      if (context.active()) more.disabled = uploading;
    }
  }

  more.addEventListener("click", load);
  file.addEventListener("change", () => {
    uploadError.hidden = true;
    uploadState.textContent = "";
    pendingUploads.delete(character.id);
    const selected = file.files[0];
    if (selected && (selected.size > maxUploadBytes || selected.size === 0)) {
      uploadError.textContent = selected.size === 0 ? "Файл пуст." : "Размер файла превышает 10 МиБ.";
      uploadError.hidden = false;
      filePicker.clear();
    } else if (selected) {
      pendingUploads.set(character.id, {file: selected, key: crypto.randomUUID()});
    }
    updateUpload();
  });
  upload.addEventListener("submit", async (event) => {
    event.preventDefault();
    const pending = pendingUploads.get(character.id);
    if (!pending || uploading || listLoading) return;
    uploading = true;
    updateUpload();
    more.disabled = true;
    uploadError.hidden = true;
    uploadState.textContent = "Загружаем файл…";
    try {
      await context.json("/attachments", {
        method: "POST",
        headers: {
          "X-Attachment-Name": encodeURIComponent(pending.file.name),
          "X-Submission-Key": pending.key,
          "Content-Type": "application/octet-stream",
        },
        body: pending.file,
      });
      if (!context.active()) return;
      pendingUploads.delete(character.id);
      filePicker.clear();
      uploadState.textContent = "Файл добавлен.";
      for (const image of grid.querySelectorAll("img")) context.releaseImage(image.src);
      grid.replaceChildren();
      cursor = 0;
      await load();
    } catch (failure) {
      if (context.handleAuth(failure)) return;
      uploadError.textContent = failure.message;
      uploadError.hidden = false;
    } finally {
      uploading = false;
      if (context.active()) {
        more.disabled = listLoading;
        updateUpload();
      }
    }
  });

  updateUpload();
  await load();
}
