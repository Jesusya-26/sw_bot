/** Render and validate the inputs requested by an authorized workspace step. */
import {mountFilePicker} from "./app-file-picker.js";

const maxUploadBytes = 10 * 1024 * 1024;

/** Prepare a browser file as the envelope accepted by the workspace endpoint. */
function readUpload(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("error", () => {
      reject(new Error("Не удалось прочитать файл. Выбери его ещё раз."));
    }, {once: true});
    reader.addEventListener("load", () => {
      resolve({
        name: file.name,
        media_type: file.type || "application/octet-stream",
        data: reader.result.split(",", 2)[1],
      });
    }, {once: true});
    reader.readAsDataURL(file);
  });
}

/**
 * Bind the page's text and file fields to the active workspace frame.
 * `submit` advances the frame with a payload or resolves a lazy payload while
 * the controls are busy. `labelText` converts server captions to UI labels.
 * Render again for every frame to hide unused fields and keep invalid input
 * available for correction when the server returns a validation error.
 */
export function createWorkspaceForm(root, {getView, submit, labelText}) {
  const field = (id) => root.querySelector("#" + id);
  const formError = field("form-error");
  const textForm = field("admin-text-form");
  const textLabel = field("admin-text-label");
  const textHint = field("admin-text-hint");
  const textField = field("admin-text");
  const fileForm = field("admin-file-form");
  const fileLabel = field("admin-file-label");
  const fileField = field("admin-file");
  mountFilePicker(fileField);
  let rejecting = false;

  function displayError(message = "", invalidField = null) {
    formError.textContent = message;
    formError.hidden = !message;
    for (const control of [textField, fileField]) {
      if (message && (invalidField === control || !invalidField && !control.form.hidden)) {
        control.setAttribute("aria-invalid", "true");
      } else {
        control.removeAttribute("aria-invalid");
      }
    }
  }

  function render(instructions, validationError, reviewIsRejecting = false) {
    if (!instructions || !validationError) {
      textForm.reset();
      fileForm.reset();
    }
    textForm.hidden = !instructions?.text;
    fileForm.hidden = !instructions?.file;
    rejecting = reviewIsRejecting || instructions?.purpose === "rejection";
    const label = labelText(instructions?.label);
    textLabel.textContent = rejecting ? "Причина отклонения" : label || "Значение";
    textHint.textContent = rejecting
      ? "Укажи причину своими словами. Она сохранится в заявке после отклонения."
      : "Введи значение в поле и нажми «Продолжить».";
    textForm.querySelector("button[type='submit']").textContent = rejecting ? "Отклонить заявку" : "Продолжить";
    fileLabel.textContent = instructions?.text ? "Файл" : label || "Файл";
    root.hidden = textForm.hidden && fileForm.hidden;
    displayError(validationError);
  }

  textField.addEventListener("input", () => displayError());
  fileField.addEventListener("change", () => displayError());
  textForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = textField.value;
    if (!text.trim()) {
      displayError(rejecting ? "Укажи причину отклонения." : "Заполни текстовое поле.", textField);
      textField.focus();
      return;
    }
    submit({view: getView(), text});
  });
  fileForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const file = fileField.files[0];
    const error = !file ? "Выбери файл для загрузки."
      : file.size > maxUploadBytes ? "Выбери файл размером до 10 МиБ." : "";
    if (error) {
      displayError(error, fileField);
      fileField.focus();
      return;
    }
    const view = getView();
    submit(async () => ({view, upload: await readUpload(file)}));
  });

  return {render, textField, fileField};
}
