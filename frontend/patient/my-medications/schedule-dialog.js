import { health } from "/api/patient/health.js";
import { $, html } from "../../shared/dom-helpers.js";
import { addDays, TIMEZONE, todayLocal } from "../../shared/display-formats.js";
import { bindDoseTiming, doseTimingFields } from "../../shared/dose-timing.js";
import { errorMessage } from "../../shared/arabic-labels.js";
import { button, field, openModal, setAlert, setBusy, toast } from "../../shared/ui-components.js";

export function openScheduleDialog(med, onSaved, from = null) {
  const today = todayLocal();
  const modal = openModal({
    title: from ? "تعديل المواعيد" : "جدول جرعات جديد",
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      ${doseTimingFields(med.unit)}
      <div class="grid grid--2 grid--keep">
        ${field(from ? "تبدأ المواعيد الجديدة" : "البداية", "start_date", { type: "date", value: today, min: from ? today : addDays(today, -7), hint: from ? "" : "حتى 7 أيام في الماضي" })}
        ${field("النهاية", "end_date", { type: "date", min: today, value: from?.end_date && from.end_date >= today ? from.end_date : "", hint: "اختياري" })}
      </div>
      ${field("ملاحظة لنفسك", "instructions", { placeholder: "مثل: بعد الأكل", maxLength: 500, value: from?.instructions ?? "" })}
    </div>`,
    footer: html`${button("إلغاء", { variant: "quiet", action: "cancel" })}${button(from ? "حفظ المواعيد" : "إنشاء الجدول", { variant: "primary", action: "create" })}`,
  });
  const root = modal.root;
  const saveSchedule = $("[data-action=create]", root);
  const startInput = $("[name=start_date]", root);
  const endInput = $("[name=end_date]", root);
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  startInput.addEventListener("input", () => (endInput.min = startInput.value));

  const timing = bindDoseTiming(root, from, {
    onValidity: (valid) => (saveSchedule.disabled = !valid),
  });

  saveSchedule.addEventListener("click", async function submitSchedule() {
    const instructions = $("[name=instructions]", root).value.trim();
    setBusy(saveSchedule, true);
    try {
      await health.createSchedule(med.id, {
        start_date: startInput.value,
        ...(endInput.value ? { end_date: endInput.value } : {}),
        timezone: TIMEZONE,
        ...timing.read(),
        ...(instructions ? { instructions } : {}),
        ...(from ? { replaces: from.id } : {}),
      });
    } catch (error) {
      setBusy(saveSchedule, false);
      setAlert($("[data-slot=error]", root), "error", errorMessage(error));
      return;
    }
    toast.success(from ? "حُفظت المواعيد الجديدة" : "أُنشئ الجدول وستصلك التذكيرات");
    modal.close();
    onSaved();
  });
}
