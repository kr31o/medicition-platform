import { health } from "/api/patient/health.js";
import { $, $$, cx, html, render } from "../../shared/dom-helpers.js";
import { count } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { startPage } from "../../shared/page-layout.js";
import { badge, button, emptyState, errorState, loading } from "../../shared/ui-components.js";
import { openMedication } from "./medication-details.js";

await startPage("PATIENT");

const BASE = "/patient/medications";
let meds = null;
let current = null;

const idInPath = () => {
  const rest = location.pathname.replace(/\/+$/, "").slice(BASE.length + 1);
  return rest ? decodeURIComponent(rest) : null;
};

const row = (med) => html`<a class="${cx("med-row", med.status === "STOPPED" && "is-dim", med.id === current && "is-selected")}" href="${BASE}/${med.id}" data-med="${med.id}"${med.id === current ? html` aria-current="true"` : ""}>
  <span class="${cx("tile", med.is_running_low && "tile--amber")}">${icon("pill", 20)}</span>
  <span class="grow">
    <span class="semi block"><bdi>${med.brand_name} ${med.strength}</bdi></span>
    <span class="${cx("small", med.is_running_low ? "qty--low" : "muted")} block">${med.is_running_low ? icon("triangle_alert", 14) : ""}المتبقي: ${count(med.quantity_on_hand, med.unit)}</span>
  </span>
  <span class="med-row__badges">
    ${med.proposed_schedules ? badge("blue", "بانتظار موافقتك") : ""}
    ${med.status === "STOPPED" ? badge("neutral", "موقوف") : med.open_schedule_id ? badge("green", "له جدول") : med.proposed_schedules ? "" : badge("amber", "بلا جدول")}
  </span>
</a>`;

function renderMedicationList() {
  const box = $("#list");
  render(box, html`<div class="card"><div class="rows">${meds.map(row)}</div></div>`);
  $$("[data-med]", box).forEach((el) =>
    el.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      selectMedication(el.dataset.med, { push: true });
    }),
  );
}

function selectMedication(id, { push = false } = {}) {
  current = id;
  if (push) history.pushState(null, "", id ? `${BASE}/${id}` : BASE);
  $("#layout").classList.toggle("has-detail", Boolean(id));
  if (meds) renderMedicationList();
  if (id) {
    openMedication(id, { changed: reloadMedicationList });
    if (push && matchMedia("(max-width: 899px)").matches) window.scrollTo({ top: 0 });
  } else {
    document.title = "أدويتي · منصة الأدوية";
    render($("#head"), "");
    render($("#medication"), html`<div class="card">${emptyState({ icon: "pill", title: "اختر دواءً من القائمة", hint: "لترى كميته المتبقية وجدول جرعاته." })}</div>`);
  }
}

async function fetchMedications() {
  const records = await health.medications();
  return records.sort((a, b) => Number(Boolean(b.proposed_schedules)) - Number(Boolean(a.proposed_schedules)));
}

async function reloadMedicationList() {
  try {
    meds = await fetchMedications();
  } catch {
    return;
  }
  renderMedicationList();
}

async function loadPatientMedications() {
  const box = $("#list");
  render(box, loading());
  try {
    meds = await fetchMedications();
  } catch (error) {
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", loadPatientMedications);
    return;
  }
  const requestedMedication = new URLSearchParams(location.search).get("medication");
  const record = requestedMedication && meds.find((item) => item.medication_id === requestedMedication);
  if (requestedMedication && !record) {
    render(
      box,
      html`<div class="card">${emptyState({
        icon: "calendar_clock",
        title: "لم يظهر الدواء في سجلك بعد",
        hint: "قد يستغرق ظهور تفاصيل الصرف بضع لحظات.",
        action: button("إعادة المحاولة", { variant: "primary", action: "retry" }),
      })}</div>`,
    );
    $("[data-action=retry]", box).addEventListener("click", loadPatientMedications);
    return;
  }
  if (meds.length === 0) {
    $("#layout").classList.add("is-empty");
    render(
      box,
      html`<div class="card">${emptyState({
        icon: "pill",
        title: "لا أدوية في سجلك بعد",
        hint: "يُضاف الدواء هنا تلقائيًا عندما تصرفه لك الصيدلية.",
        action: button("ابحث عن دواء", { variant: "primary", href: "/patient/search" }),
      })}</div>`,
    );
    return;
  }
  const wanted = record?.id ?? idInPath() ?? (matchMedia("(min-width: 900px)").matches ? meds[0].id : null);
  if (wanted && !idInPath()) history.replaceState(null, "", `${BASE}/${wanted}`);
  selectMedication(wanted);
}

$("#back").addEventListener("click", (event) => {
  event.preventDefault();
  selectMedication(null, { push: true });
});
window.addEventListener("popstate", () => selectMedication(idInPath()));

loadPatientMedications();
