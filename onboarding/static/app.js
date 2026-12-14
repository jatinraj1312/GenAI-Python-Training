"use strict";
document.documentElement.classList.add("js");
const byId = id => document.getElementById(id);
let toastTimer;
function notify(message) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4000);
}

const dialog = byId("confirm-dialog");
let onConfirm;
function confirmAction(message, action) {
  byId("dialog-description").textContent = message;
  onConfirm = action;
  dialog.showModal();
}
byId("dialog-cancel").onclick = () => dialog.close();
byId("dialog-accept").onclick = () => {
  const action = onConfirm;
  dialog.close();
  action();
};

for (const form of document.querySelectorAll("form[data-confirm],form[data-busy]")) {
  form.addEventListener("submit", event => {
    if (form.dataset.sending) {
      event.preventDefault();
      return;
    }
    if (form.dataset.confirm && !form.elements.confirmed && typeof dialog.showModal === "function") {
      event.preventDefault();
      const email = form.elements.send_mail;
      const prompt = form.dataset.confirm + (email?.checked ? " Also process the verified email list in the selected workspace mode." : "");
      confirmAction(prompt, () => {
        const flag = document.createElement("input");
        Object.assign(flag, {type:"hidden", name:"confirmed", value:"yes"});
        form.append(flag);
        form.requestSubmit();
      });
      return;
    }
    form.dataset.sending = "yes";
    form.setAttribute("aria-busy","true");
    const button = form.querySelector('button:not([type]),button[type="submit"]');
    if (button) button.disabled = true;
    const status = form.querySelector(".busy");
    if (status) { status.textContent = form.dataset.busy; status.hidden = false; }
  });
}
window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });

const reviewEditor = byId("review-letter");
if (reviewEditor && byId("saved-letter")) {
  const saved = byId("saved-letter").content.textContent;
  const generate = byId("generation-form").querySelector("button");
  const ineligible = generate.disabled;
  let dirty;
  function warnOnExit(event) {
    event.preventDefault();
    event.returnValue = true;
  }
  function updateDraft() {
    const changed = reviewEditor.value !== saved;
    if (changed === dirty) return;
    dirty = changed;
    generate.disabled = ineligible || changed;
    byId("draft-reminder").hidden = !changed;
    byId("discard-letter").hidden = !changed;
    byId("draft-status").textContent = changed ? "Unsaved changes" : "";
    if (changed) window.addEventListener("beforeunload", warnOnExit);
    else window.removeEventListener("beforeunload", warnOnExit);
  }
  reviewEditor.addEventListener("input", updateDraft);
  document.addEventListener("click", event => {
    if (!dirty || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
        event.shiftKey || event.altKey || typeof dialog.showModal !== "function") return;
    const link = event.target.closest("a[href]");
    if (!link || link.hasAttribute("download") || (link.target && link.target !== "_self")) return;
    const dest = new URL(link.href);
    if (dest.origin !== location.origin ||
        (dest.hash && dest.pathname === location.pathname && dest.search === location.search)) return;
    event.preventDefault();
    confirmAction("Leave without saving your letter edits? The saved batch letter will not change.", () => {
      reviewEditor.value = saved;
      updateDraft();
      location.assign(dest.href);
    });
  });
  document.addEventListener("submit", event => {
    if (!event.defaultPrevented && (event.target === reviewEditor.form || event.target.elements.confirmed?.value === "yes")) {
      window.removeEventListener("beforeunload", warnOnExit);
    }
  });
  byId("discard-letter").addEventListener("click", () => {
    reviewEditor.value = saved;
    updateDraft();
    reviewEditor.focus();
    notify("Unsaved edits discarded. The saved letter is unchanged.");
  });
  byId("draft-reminder").addEventListener("click", () => {
    reviewEditor.closest("details").open = true;
    reviewEditor.focus();
  });
  updateDraft();
}

const popups = [...document.querySelectorAll(".popup")];
document.addEventListener("click", event => {
  for (const popup of popups) if (!popup.contains(event.target)) popup.open = false;
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    for (const popup of popups.filter(p => p.open)) {
      popup.open = false;
      popup.querySelector("summary").focus();
    }
  }
  const search = byId("global-q");
  if (event.key === "/" && search && !event.ctrlKey && !event.metaKey && !event.altKey &&
      !dialog.open && !event.target.closest("input,textarea,select,[contenteditable=true]")) {
    event.preventDefault();
    search.focus();
  }
});

const intake = byId("intake");
if (intake) {
  if (intake.dataset.resumeUrl) history.replaceState(history.state, "", intake.dataset.resumeUrl);
  const sheet = byId("sheet"), zone = byId("drop-zone"), fileInput = byId("template-file");
  const editor = byId("editor"), templateStatus = byId("template-status");
  let version = 0, resetting = false;
  function showFile() {
    const file = sheet.files[0];
    let error = "";
    if (file && !sheet.accept.split(",").some(ext => file.name.toLowerCase().endsWith(ext))) error = "Choose one of the supported spreadsheet formats.";
    else if (file && (!file.size || file.size > Number(sheet.dataset.limit))) error = "This spreadsheet is empty or exceeds the size limit.";
    sheet.setCustomValidity(error);
    byId("sheet-error").textContent = error;
    byId("file-info").textContent = file ? `${file.name} (${(file.size / 1024).toFixed(1)} KiB) ${error ? "" : "selected"}` :
      (sheet.required ? "No spreadsheet selected." : "Using the saved roster.");
    byId("remove-sheet").hidden = !file;
  }
  sheet.onchange = showFile;
  byId("remove-sheet").onclick = () => { sheet.value = ""; showFile(); sheet.focus(); };
  for (const type of ["dragover","dragleave","drop"]) zone.addEventListener(type, event => {
    event.preventDefault();
    zone.classList.toggle("over",type === "dragover");
    if (type !== "drop") return;
    if (event.dataTransfer.files.length !== 1) { notify("Drop one spreadsheet at a time."); return; }
    sheet.files = event.dataTransfer.files;
    showFile();
  });
  const example = {employee_id:"0007", name:"Avery Example", department:"Design", role:"Product Designer", joining_date:"2026-03-16", manager:"Jordan Example"};
  function preview() {
    byId("example-preview").textContent = editor.value.replace(/\{\{\s*([a-z_]+)\s*\}\}/g,
      (whole, key) => Object.hasOwn(example, key) ? example[key] : whole);
  }
  editor.oninput = preview;
  preview();
  fileInput.onchange = async () => {
    const file = fileInput.files[0], current = ++version;
    fileInput.setCustomValidity("");
    templateStatus.textContent = "";
    if (!file) return;
    try {
      if (!file.name.toLowerCase().endsWith(".txt") || file.size > 16384) throw new Error();
      fileInput.setCustomValidity("Wait for the template to finish loading.");
      const text = new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
      if (current !== version) return;
      editor.value = text;
      fileInput.value = "";
      fileInput.setCustomValidity("");
      templateStatus.textContent = `Imported ${file.name} into the editor.`;
      preview();
      notify("Template imported. You can edit it below.");
    } catch {
      if (current !== version) return;
      const error = "Choose a UTF-8 .txt file up to 16 KiB, or restore the default.";
      fileInput.setCustomValidity(error);
      templateStatus.textContent = error;
    }
  };
  byId("restore").onclick = () => {
    ++version;
    editor.value = byId("default-letter").content.textContent;
    fileInput.value = ""; fileInput.setCustomValidity(""); templateStatus.textContent = "";
    preview(); notify("Default template restored.");
  };
  intake.addEventListener("reset", event => {
    if (!resetting) {
      event.preventDefault();
      confirmAction("Clear this selection and restore the original form?", () => {
        resetting = true; intake.reset(); resetting = false;
      });
    } else {
      ++version;
      setTimeout(() => {
        fileInput.setCustomValidity(""); templateStatus.textContent = "";
        showFile(); preview(); notify("Form reset.");
      }, 0);
    }
  });
}
