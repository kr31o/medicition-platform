import { html, render } from "./dom-helpers.js";
import { icon } from "./icons.js";
import { errorState, loading } from "./ui-components.js";

export async function showPrescription(container, fetchPrescription) {
  render(container, loading("نحمّل صورة الوصفة…"));
  let file;
  try {
    file = await fetchPrescription();
  } catch (error) {
    render(container, errorState(error));
    return;
  }
  const url = URL.createObjectURL(file.blob);
  render(
    container,
    file.type.startsWith("application/pdf")
      ? html`<div class="rx-file">
          <span class="tile">${icon("file_text", 22)}</span>
          <div class="stack stack--xs">
            <div class="semi">الوصفة ملف PDF</div>
            <a class="btn btn--soft btn--sm" href="${url}" target="_blank" rel="noopener">${icon("external_link", 16)}فتح الملف</a>
          </div>
        </div>`
      : html`<a class="rx-photo" href="${url}" target="_blank" rel="noopener" title="فتح الصورة بحجمها الكامل">
          <img src="${url}" alt="صورة الوصفة">
          <span class="rx-photo__hint">${icon("external_link", 14)}اضغط للتكبير</span>
        </a>`,
  );
}
