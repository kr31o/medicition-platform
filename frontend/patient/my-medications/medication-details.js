import { health } from "/api/patient/health.js";
import { $, cx, html, render } from "../../shared/dom-helpers.js";
import { count, formatDateTime } from "../../shared/display-formats.js";
import { dosageForm, packUnit } from "../../shared/arabic-labels.js";
import { alertBox, button, confirmDialog, errorState, field, loading, setBusy, toast } from "../../shared/ui-components.js";
import { bindScheduleActions, doseSchedules } from "./dose-schedules.js";

let id = null;
let med = null;
let onChanged = () => {};

function renderMedicationDetails() {
  document.title = `${med.brand_name} ${med.strength} · منصة الأدوية`;
  render(
    $("#head"),
    html`<header class="detail-head">
      <div>
        <h2>${med.brand_name} <span class="soft">${med.strength}</span></h2>
        <div class="small muted">${med.generic_name} · ${dosageForm[med.dosage_form] ?? med.dosage_form}</div>
      </div>
      <div class="page-head__actions">
        ${med.status === "ACTIVE" ? button("إيقاف الدواء", { variant: "outline", action: "stop" }) : button("إعادة التفعيل", { variant: "primary", action: "reactivate" })}
      </div>
    </header>`,
  );
  render(
    $("#medication"),
    html`<div class="detail-grid">
      <div>
        ${doseSchedules(med)}
      </div>

      <div class="stack">
        <div class="card"><div class="card__body stack">
          <div>
            <div class="small muted">الكمية المتبقية</div>
            <div class="${cx("qty", med.is_running_low && "qty--low")}">${count(med.quantity_on_hand, med.unit)}</div>
          </div>
          ${med.is_running_low ? alertBox("warning", "الدواء على وشك النفاد.", { action: button("اطلبه", { size: "sm", href: `/patient/search?q=${encodeURIComponent(med.brand_name)}` }) }) : ""}
          <div class="inline-form">
            ${field(`نبهني عند (${packUnit[med.unit]})`, "min_quantity", { type: "number", value: med.min_quantity ?? "", min: 0, step: "any" })}
            <button type="button" class="btn btn--soft btn--field" data-action="save-min" disabled>حفظ</button>
          </div>
          <p class="tiny muted">الحد الأدنى للتنبيه قبل النفاد</p>
        </div></div>
        <div class="card"><div class="card__body">
          <h3 class="card-title">مصدر الكمية</h3>
          ${med.acquisitions.map(
            (a) => html`<div class="kv block">
              <div class="semi">+${count(a.units_added, med.unit)} (${count(a.packs, "box")})</div>
              <div class="tiny muted">${a.pharmacy.name} · ${formatDateTime(a.acquired_at)} · <a href="/patient/orders/${a.order_id}">الطلب</a></div>
            </div>`,
          )}
        </div></div>
      </div>
    </div>`,
  );
  bindMedicationActions();
}

async function updateMedication(body, buttonElement) {
  setBusy(buttonElement, true);
  try {
    await health.updateMedication(id, body);
    toast.success("حُفظ");
  } catch (error) {
    setBusy(buttonElement, false);
    toast.error(error);
    return;
  }
  await loadMedicationDetails();
}

function bindMedicationActions() {
  $("[data-action=stop]")?.addEventListener("click", () =>
    confirmDialog({
      title: "إيقاف الدواء؟",
      message: "سينتهي جدول جرعاته وتتوقف التذكيرات. يبقى سجله محفوظًا.",
      confirmLabel: "إيقاف",
      danger: true,
      onConfirm: async () => {
        await health.updateMedication(id, { status: "STOPPED" });
        toast.success("حُفظ");
        await loadMedicationDetails();
      },
    }),
  );
  $("[data-action=reactivate]")?.addEventListener("click", (event) => updateMedication({ status: "ACTIVE" }, event.currentTarget));

  const minimumQuantity = $("[name=min_quantity]");
  const saveMinimum = $("[data-action=save-min]");
  minimumQuantity.addEventListener("input", () => (saveMinimum.disabled = false));
  saveMinimum.addEventListener("click", () => updateMedication({ min_quantity: minimumQuantity.value === "" ? null : minimumQuantity.value }, saveMinimum));
  bindScheduleActions(med, loadMedicationDetails);
}

async function loadMedicationDetails() {
  const mine = id;
  if (!med) {
    render($("#head"), "");
    render($("#medication"), loading());
  }
  let next;
  try {
    next = await health.medication(mine);
  } catch (error) {
    if (mine !== id) return;
    render($("#medication"), errorState(error, { retry: true }));
    $("[data-action=retry]", $("#medication")).addEventListener("click", loadMedicationDetails);
    return;
  }
  if (mine !== id) return;
  const changed = med !== null;
  med = next;
  renderMedicationDetails();
  if (changed) onChanged();
}

export function openMedication(next, { changed } = {}) {
  id = next;
  med = null;
  if (changed) onChanged = changed;
  loadMedicationDetails();
}
