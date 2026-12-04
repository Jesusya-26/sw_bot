/** Render the Mini App's confirmation sheet for actions that discard or delete data. */
let activeDialog = null;

/**
 * Ask the user to confirm one action. Resolve true only for the explicit
 * confirmation button. Closing the dialog with Escape or using Cancel is safe.
 * Return false for any second request while another confirmation is in progress.
 * The native HTML dialog keeps keyboard focus and pointer input inside the sheet.
 */
export function confirmAction({title, description, confirmLabel, cancelLabel = "Отмена"}) {
  if (activeDialog) return Promise.resolve(false);

  const dialog = document.createElement("dialog");
  dialog.className = "app-confirmation";

  const form = document.createElement("form");
  form.method = "dialog";

  const heading = document.createElement("h2");
  heading.id = "app-confirmation-title";
  heading.textContent = title;
  dialog.setAttribute("aria-labelledby", heading.id);

  const explanation = document.createElement("p");
  explanation.id = "app-confirmation-description";
  explanation.textContent = description;
  dialog.setAttribute("aria-describedby", explanation.id);

  const actions = document.createElement("div");
  actions.className = "app-confirmation-actions";
  const cancel = document.createElement("button");
  cancel.value = "cancel";
  cancel.textContent = cancelLabel;
  cancel.autofocus = true;
  const confirm = document.createElement("button");
  confirm.value = "confirm";
  confirm.textContent = confirmLabel;
  actions.append(cancel, confirm);
  form.append(heading, explanation, actions);
  dialog.append(form);

  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      activeDialog = null;
      dialog.remove();
      resolve(dialog.returnValue === "confirm");
    }, {once: true});
    document.body.append(dialog);
    activeDialog = dialog;
    dialog.showModal();
  });
}

/** Prompt before replacing a draft whose edits have not been saved. */
export function confirmDraftDiscard() {
  return confirmAction({
    title: "Сбросить изменения?",
    description: "Несохранённые правки в этой форме будут потеряны.",
    confirmLabel: "Сбросить правки",
    cancelLabel: "Продолжить редактирование",
  });
}
