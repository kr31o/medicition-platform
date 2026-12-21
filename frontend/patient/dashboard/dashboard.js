import { health } from "/api/patient/health.js";
import { orders } from "/api/patient/orders.js";
import { patients } from "/api/patient/profile.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { addDays, count, formatDateTime, formatDayLong, todayLocal } from "../../shared/display-formats.js";
import { startPage } from "../../shared/page-layout.js";
import { doseState, doseStateTone } from "../../shared/arabic-labels.js";
import { alertBox, badge, button, emptyState, errorState, loading } from "../../shared/ui-components.js";
import { renderDoseList } from "./daily-doses.js";

await startPage("PATIENT");

const data = { profile: undefined, quoted: [], meds: [] };

function drawAlerts() {
  const low = data.meds.filter((m) => m.is_running_low && m.status === "ACTIVE");
  const proposed = data.meds.filter((m) => m.proposed_schedules && m.status === "ACTIVE");
  const box = $("#alerts");
  box.hidden = !(data.profile === null || low.length || proposed.length || data.quoted.length);
  render(
    box,
    html`${data.profile === null ? alertBox("warning", "أكمل ملفك الشخصي لتتمكن من الطلب.", { action: button("إكمال الملف", { size: "sm", href: "/patient/profile" }) }) : ""}
    ${data.quoted.map((o) =>
      alertBox("info", `عرض ${o.pharmacy.name} لوصفتك جاهز وينتظر موافقتك.`, { action: button("مراجعة العرض", { size: "sm", href: `/patient/orders/${o.id}` }) }),
    )}
    ${proposed.map((m) =>
      alertBox("info", `مواعيد ${m.brand_name} ${m.strength} بانتظار موافقتك. راجعها وتأكد من مطابقتها لوصفة الطبيب.`, {
        action: button("مراجعة الجدول", { size: "sm", href: `/patient/medications/${m.id}` }),
      }),
    )}
    ${low.map((m) =>
      alertBox("warning", `${m.brand_name} ${m.strength} على وشك النفاد: بقي ${count(m.quantity_on_hand, m.unit)}.`, {
        action: button("اطلبه", { size: "sm", href: `/patient/search?q=${encodeURIComponent(m.brand_name)}` }),
      }),
    )}`,
  );
}

const today = todayLocal();
let date = today;
let dayAsk = 0;

function drawDayLabel() {
  render(
    $("#day-label"),
    html`<h2>${date === today ? "جرعات اليوم" : formatDayLong(date)}</h2>
    ${date !== today ? button("العودة إلى اليوم", { size: "sm", action: "today" }) : html`<span class="small muted">${formatDayLong(date)}</span>`}`,
  );
  $("[data-action=today]", $("#day-label"))?.addEventListener("click", () => setDate(today));
}

async function loadDay({ justRecorded = null, quiet = false } = {}) {
  const mine = ++dayAsk;
  const box = $("#doses");
  if (!quiet) render(box, loading());
  let doses;
  try {
    doses = (await health.day(date)).doses;
  } catch (error) {
    if (mine !== dayAsk) return;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", () => loadDay());
    return;
  }
  if (mine !== dayAsk) return;
  if (doses.length === 0) {
    render(
      box,
      emptyState({
        icon: "calendar_days",
        title: date === today ? "لا جرعات اليوم" : "لا جرعات في هذا اليوم",
        hint: "الجرعات تظهر من جداول أدويتك النشطة.",
        action: button("أدويتي وجداولها", { variant: "soft", href: "/patient/medications" }),
      }),
    );
    return;
  }
  renderDoseList(box, doses, {
    justRecorded,
    onRecorded: (key) => {
      loadDay({ justRecorded: key, quiet: true });
      loadHistory();
      loadMeds();
    },
  });
}

function setDate(next) {
  date = next;
  drawDayLabel();
  loadDay();
}

async function loadHistory() {
  const box = $("#history");
  let items;
  try {
    items = (await health.history({ limit: 10 })).items;
  } catch (error) {
    render(box, html`<div class="card__body">${errorState(error)}</div>`);
    return;
  }
  render(
    box,
    items.length === 0
      ? emptyState({ title: "لا سجل بعد", hint: "كل جرعة تسجّلها تظهر هنا." })
      : html`<div class="table-wrap">
          <table class="table table--compact table--stack">
            <thead><tr><th>الموعد</th><th>الدواء</th><th>الحالة</th><th>وقت التسجيل</th></tr></thead>
            <tbody>
              ${items.map(
                (h) => html`<tr>
                  <td class="nowrap" data-label="الموعد">${formatDateTime(h.scheduled_at)}</td>
                  <td class="semi" data-label="الدواء">${h.medication.brand_name} ${h.medication.strength}</td>
                  <td data-label="الحالة">${badge(doseStateTone[h.status], doseState[h.status])}</td>
                  <td class="nowrap muted" data-label="وقت التسجيل">${formatDateTime(h.taken_at ?? h.recorded_at)}</td>
                </tr>`,
              )}
            </tbody>
          </table>
        </div>`,
  );
}

async function loadMeds() {
  try {
    data.meds = await health.medications();
  } catch {
    return;
  }
  drawAlerts();
}

async function loadQuoted() {
  try {
    data.quoted = (await orders.mine({ status: "QUOTED", limit: 5 })).items;
  } catch {
    return;
  }
  drawAlerts();
}

async function loadProfile() {
  try {
    data.profile = await patients.me();
  } catch {
    return;
  }
  if (data.profile) $("#greeting").textContent = `أهلًا، ${data.profile.full_name.split(" ")[0]}`;
  drawAlerts();
}

$("#previous").addEventListener("click", () => setDate(addDays(date, -1)));
$("#next").addEventListener("click", () => setDate(addDays(date, 1)));

drawDayLabel();
loadDay();
loadHistory();
loadProfile();
loadMeds();
loadQuoted();
function refreshDashboard() {
  if (document.visibilityState !== "visible") return;
  loadDay({ quiet: true });
  loadMeds();
  loadQuoted();
}

setInterval(refreshDashboard, 60_000);
document.addEventListener("visibilitychange", refreshDashboard);
