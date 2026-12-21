import { orders } from "/api/pharmacy/orders.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { bindDoseTiming, doseTimingFields } from "../../shared/dose-timing.js";
import { errorMessage, fieldErrors } from "../../shared/arabic-labels.js";
import { button, field, openModal, setAlert, setBusy, toast } from "../../shared/ui-components.js";

export function mountDoseForm(container, { item, onValidity }) {
  const start = item.dose_plan;
  render(
    container,
    html`<div class="stack dose-form">
      ${doseTimingFields(item.pack_unit)}
      <div class="grid grid--2 grid--keep">
        ${field("المدة بالأيام", "duration_days", { type: "number", value: start?.duration_days ?? "", min: 1, max: 365, step: 1, hint: "فارغة: الدواء مستمر" })}
        ${field("تعليمات", "instructions", { value: start?.instructions ?? "", maxLength: 300, placeholder: "مثل: بعد الأكل" })}
      </div>
    </div>`,
  );
  const root = container.firstElementChild;

  const timing = bindDoseTiming(root, start, { reuseLastDose: true, onValidity });
  return {
    valid: timing.valid,
    read() {
      const duration = $("[name=duration_days]", root).value.trim();
      const instructions = $("[name=instructions]", root).value.trim();
      const { days_of_week, times } = timing.read();
      return {
        days_of_week: days_of_week.sort(),
        times,
        ...(duration ? { duration_days: Number(duration) } : {}),
        ...(instructions ? { instructions } : {}),
      };
    },
  };
}

export function planError(error) {
  const first = Object.values(fieldErrors(error))[0];
  return first && error.code !== "VALIDATION_ERROR" ? `${errorMessage(error)} ${first}` : errorMessage(error);
}

export function openDosePlanDialog({ order, item, onSaved }) {
  const dispensed = order.status === "DISPENSED";
  const modal = openModal({
    title: `اقتراح مواعيد ${item.brand_name} ${item.strength}`,
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <p class="small soft">يراجع المريض المواعيد في «أدويتي». يبقى جدوله الحالي كما هو حتى يوافق على التغيير.</p>
      <div data-slot="form"></div>
    </div>`,
    footer: html`${item.dose_plan && !dispensed ? button("حذف المواعيد", { variant: "danger-outline", action: "remove" }) : ""}
      <span class="grow"></span>
      ${button("إلغاء", { variant: "quiet", action: "cancel" })}${button(dispensed ? "إرسال الاقتراح" : "حفظ المواعيد", { variant: "primary", action: "save" })}`,
  });
  const root = modal.root;
  const save = $("[data-action=save]", root);
  const errorBox = $("[data-slot=error]", root);
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  const form = mountDoseForm($("[data-slot=form]", root), {
    item,
    onValidity: (ok) => (save.disabled = !ok),
  });

  async function saveDosePlan(plan, buttonElement) {
    setBusy(buttonElement, true);
    let updated;
    try {
      updated = await orders.setDosePlan(order.id, item.id, plan);
    } catch (error) {
      setBusy(buttonElement, false);
      setAlert(errorBox, "error", planError(error));
      return;
    }
    toast.success(plan ? (dispensed ? "أُرسل اقتراح المواعيد للمريض" : "حُفظت المواعيد") : "حُذفت المواعيد");
    modal.close();
    onSaved?.(updated);
  }

  save.addEventListener("click", () => saveDosePlan(form.read(), save));
  $("[data-action=remove]", root)?.addEventListener("click", (event) => saveDosePlan(null, event.currentTarget));
  return modal;
}
