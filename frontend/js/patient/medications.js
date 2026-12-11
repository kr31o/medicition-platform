/**
 * أدويتي: الأدوية المصروفة للمريض، وبجانبها تفاصيل الدواء المختار (الكمية وجدول الجرعات).
 * [قرار المستخدم] صفحة الدواء دُمجت هنا: /patient/medications/<id> هي الصفحة نفسها والدواء مختار.
 * على الجوال تظهر القائمة أو التفاصيل، وزر «كل أدويتي» يعود إلى القائمة.
 * والدواء الذي اقترح له الصيدلي جدول جرعات تظهر عليه شارة «جدول مقترح».
 */

import { health } from "../shared/api.js";
import { $, $$, cx, html, render } from "../shared/dom.js";
import { count } from "../shared/format.js";
import { icon } from "../shared/icons.js";
import { startPage } from "../shared/layout.js";
import { badge, button, emptyState, errorState, loading } from "../shared/ui.js";
import { openMedication } from "./medication-detail.js";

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
    ${med.proposed_schedules && med.status !== "STOPPED" ? badge("blue", "جدول مقترح") : ""}
    ${med.status === "STOPPED" ? badge("neutral", "موقوف") : med.open_schedule_id ? badge("green", "له جدول") : badge("amber", "بلا جدول")}
  </span>
</a>`;

function drawList() {
  const box = $("#list");
  render(box, html`<div class="card"><div class="rows">${meds.map(row)}</div></div>`);
  $$("[data-med]", box).forEach((el) =>
    el.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return; // تبويب جديد كما يريد المستخدم
      event.preventDefault();
      select(el.dataset.med, { push: true });
    }),
  );
}

function select(id, { push = false } = {}) {
  current = id;
  if (push) history.pushState(null, "", id ? `${BASE}/${id}` : BASE);
  $("#layout").classList.toggle("has-detail", Boolean(id));
  if (meds) drawList();
  if (id) {
    openMedication(id, { changed: reloadList });
    // على الجوال اللوحة تحت القائمة المخفية: نبدأ من أعلاها.
    if (push && matchMedia("(max-width: 899px)").matches) window.scrollTo({ top: 0 });
  } else {
    document.title = "أدويتي · منصة الأدوية";
    render($("#head"), "");
    render($("#medication"), html`<div class="card">${emptyState({ icon: "pill", title: "اختر دواءً من القائمة", hint: "لترى كميته المتبقية وجدول جرعاته." })}</div>`);
  }
}

async function reloadList() {
  try {
    meds = await health.medications();
  } catch {
    return;
  }
  drawList();
}

async function load() {
  const box = $("#list");
  render(box, loading());
  try {
    meds = await health.medications();
  } catch (error) {
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", load);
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
  // على الشاشة الواسعة يُفتح أول دواء إن لم يُختر دواء في الرابط.
  const wanted = idInPath() ?? (matchMedia("(min-width: 900px)").matches ? meds[0].id : null);
  if (wanted && !idInPath()) history.replaceState(null, "", `${BASE}/${wanted}`);
  select(wanted);
}

$("#back").addEventListener("click", (event) => {
  event.preventDefault();
  select(null, { push: true });
});
window.addEventListener("popstate", () => select(idInPath()));

load();
