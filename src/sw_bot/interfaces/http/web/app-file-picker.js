/**
 * Give a single-file input the Mini App's action label and a wrapping filename.
 * The existing input remains the focus and click target, preserving labels,
 * browser validation, the system picker, and listeners owned by the form.
 * Use `clear` for a programmatic reset and `setName` when a caller stages the
 * file outside the input. Native form resets update the name automatically.
 */
export function mountFilePicker(input) {
  const picker = document.createElement("span");
  picker.className = "app-file-picker";
  const action = document.createElement("span");
  action.className = "app-file-picker-action";
  const label = document.createElement("span");
  label.textContent = "Выбрать файл";
  label.setAttribute("aria-hidden", "true");
  const name = document.createElement("span");
  name.className = "app-file-picker-name";
  name.dir = "auto";
  // The actual file control exposes its selection and keeps the original label.
  name.setAttribute("aria-hidden", "true");

  const setName = (value) => {
    const text = value || "Файл не выбран";
    if (name.textContent !== text) name.textContent = text;
  };
  const refresh = () => setName(input.files[0]?.name);
  input.before(picker);
  picker.append(action, name);
  action.append(label, input);
  input.addEventListener("change", refresh);
  input.form?.addEventListener("reset", () => setTimeout(refresh, 0));
  refresh();
  return {
    setName,
    clear() {
      input.value = "";
      refresh();
    },
  };
}
