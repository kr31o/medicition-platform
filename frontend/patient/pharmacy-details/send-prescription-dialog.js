import { newIdempotencyKey } from "/api/shared/client.js";
import { orders } from "/api/patient/orders.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { icon } from "../../shared/icons.js";
import { errorMessage } from "../../shared/arabic-labels.js";
import { button, field, openModal, setAlert, setBusy, toast } from "../../shared/ui-components.js";

const MAX_BYTES = 5 * 1024 * 1024;
const TYPES = ["image/jpeg", "image/png", "application/pdf"];

export function openPrescriptionDialog({ pharmacy }) {
  let file = null;
  let preview = null;
  let key = newIdempotencyKey();
  const modal = openModal({
    title: "إرسال صورة وصفة",
    onClose: () => preview && URL.revokeObjectURL(preview),
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <p class="small soft">إلى <bdi class="semi">${pharmacy.name}</bdi>. يقرأ الصيدلي الوصفة، ويختار أدويتها من مخزونه ويعلّم ما ليس عنده، ثم يصلك العرض بسعره لتوافق عليه قبل الصرف.</p>
      <button type="button" class="rx-drop" data-action="pick">
        <span class="rx-drop__body" data-slot="preview">
          <span class="tile">${icon("camera", 22)}</span>
          <span class="semi">صوّر الوصفة أو اختر صورة</span>
          <span class="tiny muted">صورة JPEG أو PNG، أو ملف PDF، حتى 5 ميغابايت</span>
        </span>
      </button>
      <input type="file" name="file" hidden accept="image/jpeg,image/png,application/pdf">
      ${field("ملاحظة للصيدلي (اختيارية)", "note", { multiline: true, maxLength: 500, hint: "مثل: أحتاجها اليوم، أو: علبة واحدة من كل دواء" })}
    </div>`,
    footer: html`${button("إلغاء", { variant: "quiet", action: "cancel" })}${button("إرسال الوصفة", { variant: "primary", icon: "send", action: "send" })}`,
  });
  const root = modal.root;
  const input = $("[name=file]", root);
  const send = $("[data-action=send]", root);
  const errorBox = $("[data-slot=error]", root);
  send.disabled = true;

  $("[data-action=pick]", root).addEventListener("click", () => input.click());
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  $("[name=note]", root).addEventListener("input", () => (key = newIdempotencyKey()));
  input.addEventListener("change", () => {
    const chosen = input.files?.[0];
    input.value = "";
    if (!chosen) return;
    if (!TYPES.includes(chosen.type)) {
      setAlert(errorBox, "error", "نوع الملف غير مدعوم. المسموح: صورة JPEG أو PNG، أو ملف PDF.");
      return;
    }
    if (chosen.size > MAX_BYTES) {
      setAlert(errorBox, "error", "الملف أكبر من 5 ميغابايت. صوّر الوصفة من جديد بدقة أقل.");
      return;
    }
    setAlert(errorBox, "error", "");
    file = chosen;
    key = newIdempotencyKey();
    if (preview) URL.revokeObjectURL(preview);
    preview = chosen.type === "application/pdf" ? null : URL.createObjectURL(chosen);
    render(
      $("[data-slot=preview]", root),
      preview
        ? html`<img class="rx-drop__image" src="${preview}" alt="الوصفة المختارة"><span class="tiny muted">اضغط لاختيار صورة أخرى</span>`
        : html`<span class="tile">${icon("file_text", 22)}</span><span class="semi"><bdi>${chosen.name}</bdi></span><span class="tiny muted">اضغط لاختيار ملف آخر</span>`,
    );
    send.disabled = false;
  });

  send.addEventListener("click", async () => {
    const note = $("[name=note]", root).value.trim();
    setBusy(send, true);
    let created;
    try {
      created = await orders.sendPrescription(pharmacy.id, file, note, key);
    } catch (error) {
      setBusy(send, false);
      setAlert(errorBox, "error", errorMessage(error));
      return;
    }
    toast.later("أُرسلت الوصفة. يصلك إشعار حين يجهز عرض الصيدلية.");
    location.href = `/patient/orders/${created.id}`;
  });
  return modal;
}
