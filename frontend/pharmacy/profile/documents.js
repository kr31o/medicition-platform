import { pharmacies } from "/api/pharmacy/profile.js";
import { $, $$, html, render } from "../../shared/dom-helpers.js";
import { formatDateTime } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { documentType } from "../../shared/arabic-labels.js";
import { confirmDialog, errorState, iconButton, setBusy, toast } from "../../shared/ui-components.js";

export function setupDocuments(status) {
  const locked = ["ACTIVE", "SUSPENDED"].includes(status);
  render($("#document-type"), Object.entries(documentType).map(([value, label]) => html`<option value="${value}">${label}</option>`));
  $("#upload").addEventListener("click", () => $("#file").click());
  $("#file").addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const upload = $("#upload");
    setBusy(upload, true);
    try {
      await pharmacies.upload($("#document-type").value, file);
      toast.success("رُفعت الوثيقة");
      loadDocuments(locked);
    } catch (error) {
      toast.error(error);
    } finally {
      setBusy(upload, false);
    }
  });
  loadDocuments(locked);
}

async function loadDocuments(locked) {
  const box = $("#documents");
  let docs;
  try {
    docs = await pharmacies.documents();
  } catch (error) {
    render(box, errorState(error));
    return;
  }
  if (!docs.length) {
    render(box, html`<p class="muted">لم تُرفع وثائق بعد. رخصة الصيدلية مطلوبة للاعتماد.</p>`);
    return;
  }
  render(
    box,
    docs.map(
      (doc) => html`<div class="doc">
        <span class="tile tile--blue">${icon("file_text", 20)}</span>
        <div class="grow">
          <div class="semi">${documentType[doc.document_type] ?? doc.document_type}</div>
          <div class="tiny muted"><bdi>${doc.original_filename}</bdi> · <bdi>${Math.max(1, Math.round(doc.size_bytes / 1024))} كيلوبايت</bdi> · ${formatDateTime(doc.created_at)}</div>
        </div>
        ${iconButton("download", "تنزيل", { data: { download: doc.id } })}
        ${locked ? "" : iconButton("trash_2", "حذف", { danger: true, data: { remove: doc.id } })}
      </div>`,
    ),
  );
  $$("[data-download]", box).forEach((el) => el.addEventListener("click", () => pharmacies.download(el.dataset.download).catch(toast.error)));
  $$("[data-remove]", box).forEach((el) =>
    el.addEventListener("click", () =>
      confirmDialog({
        title: "حذف الوثيقة؟",
        confirmLabel: "حذف",
        danger: true,
        onConfirm: async () => {
          await pharmacies.deleteDocument(el.dataset.remove);
          loadDocuments(locked);
        },
      }),
    ),
  );
}
