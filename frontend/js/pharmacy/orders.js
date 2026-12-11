/**
 * طلبات الصيدلية، وهي صفحتها الأولى بعد الدخول: تنبيهات ما ينقص الصيدلية (المكان، الدوام،
 * المخزون المنخفض أو الفارغ)، ثم الطلبات بتبويباتها. الضغط على طلب يفتح تفاصيله.
 * [قرار المستخدم] رئيسية الصيدلية دُمجت هنا، وحُذفت بطاقات الأرقام: العدد على التبويبات نفسها.
 * ومعها الوصفات بالصورة: «وصفات للمراجعة» (تختار أدويتها) و«بانتظار المريض» (أُرسل عرضها).
 */

import { inventory, orders, pharmacies } from "../shared/api.js";
import { $, html, render } from "../shared/dom.js";
import { count, formatMoney, relativeTime } from "../shared/format.js";
import { openNowBadge } from "../shared/hours.js";
import { icon } from "../shared/icons.js";
import { startPage } from "../shared/layout.js";
import { isPrescription, orderStatusBadge, prescriptionBadge } from "../shared/orders.js";
import { alertBox, button, emptyState, errorState, loading, renderPager, renderTabs } from "../shared/ui.js";
import { activePharmacy, hasOwnPoint } from "./mine.js";

await startPage("PHARMACY");

const TABS = [
  { label: "جديدة", status: "PENDING" },
  { label: "وصفات للمراجعة", status: "IN_REVIEW" },
  { label: "بانتظار المريض", status: "QUOTED" },
  { label: "مصروفة", status: "DISPENSED" },
  { label: "مرفوضة وملغاة", status: "REJECTED,CANCELLED" },
];
const PAGE_SIZE = 15;

let tab = 0;
let page = 1;
let counts = {};
let ask = 0;

// ----------------------------------------------------------------------------- التنبيهات

const alerts = { place: "", hours: "", stock: "" };

function drawAlerts() {
  const box = $("#alerts");
  box.hidden = !(alerts.place || alerts.hours || alerts.stock);
  render(box, html`${alerts.place}${alerts.hours}${alerts.stock}`);
}

function profileAlerts(pharmacy) {
  alerts.place = hasOwnPoint(pharmacy)
    ? ""
    : alertBox("warning", `صيدليتك مسجلة على مركز ${pharmacy.city} لا على مكانها. حدّد نقطتها على الخريطة ليرى المرضى بُعدها الصحيح عنهم.`, {
        action: button("تحديد المكان", { size: "sm", href: "/pharmacy/profile" }),
      });
  alerts.hours = pharmacy.opening_hours
    ? ""
    : alertBox("warning", "لم تكتب دوام صيدليتك بعد، فلا يعرف المرضى متى تفتح.", { action: button("كتابة الدوام", { size: "sm", href: "/pharmacy/profile" }) });
  drawAlerts();
}

async function loadStock() {
  let low;
  let all;
  try {
    [low, all] = await Promise.all([inventory.list({ low_stock: true, limit: 3 }), inventory.list({ limit: 1 })]);
  } catch {
    return;
  }
  if (all.total === 0) {
    // مخزون فارغ = لا يجد المرضى الصيدلية في أي بحث (البحث يكون عن دواء متوفر).
    alerts.stock = alertBox("warning", "مخزونك فارغ، فلن تظهر صيدليتك للمرضى. المريض يبحث عن دواء فتظهر له الصيدليات التي تعرضه في مخزونها.", {
      action: button("إضافة أدوية", { size: "sm", href: "/pharmacy/inventory" }),
    });
  } else if (low.total > 0) {
    const names = low.items.map((item) => `${item.medication ? `${item.medication.brand_name} ${item.medication.strength}` : "دواء"} (${count(item.quantity, "box")})`);
    const more = low.total - low.items.length;
    alerts.stock = alertBox("warning", `مخزون منخفض: ${names.join("، ")}${more > 0 ? `، و${count(more, "item")} غيرها` : ""}.`, {
      action: button("عرض المخزون المنخفض", { size: "sm", href: "/pharmacy/inventory?low=1" }),
    });
  } else alerts.stock = "";
  drawAlerts();
}

// ----------------------------------------------------------------------------- الطلبات

function drawTabs() {
  // عدّاد على التبويبات التي تنتظر الصيدلية (بالأحمر)، وعلى ما ينتظر المريض.
  const badges = [counts.PENDING, counts.IN_REVIEW, counts.QUOTED, 0, 0];
  renderTabs(
    $("#tabs"),
    TABS.map((t, i) => ({ label: t.label, count: badges[i], countTone: i < 2 ? "alert" : undefined })),
    tab,
    (next) => {
      tab = next;
      page = 1;
      drawTabs();
      load(true);
    },
  );
}

const card = (order) => html`<a class="card card--link" href="/pharmacy/orders/${order.id}">
  <div class="card__body between">
    <div class="result">
      <span class="tile">${icon(isPrescription(order) ? "scroll_text" : "user_round", 20)}</span>
      <div>
        <div><span class="strong">${order.patient?.name}</span> ${prescriptionBadge(order)} <span class="tiny muted">${relativeTime(order.created_at)}</span></div>
        <div class="small soft">${order.items.length ? order.items.map((i) => `${i.brand_name} ${i.strength} × ${i.quantity}`).join("، ") : "صورة وصفة: افتحها واختر أدويتها من مخزونك"}</div>
        ${order.patient_note ? html`<div class="tiny note-text">ملاحظة: ${order.patient_note}</div>` : ""}
      </div>
    </div>
    <div class="stack stack--sm order-card__side">
      ${orderStatusBadge(order.status)}
      ${order.items.length ? html`<span class="price">${formatMoney(order.total_amount, order.currency)}</span>` : ""}
    </div>
  </div>
</a>`;

async function load(fresh = false) {
  const mine = ++ask;
  const box = $("#list");
  if (fresh) {
    render(box, loading());
    render($("#pager"), "");
  }
  let result;
  try {
    [result, counts] = await Promise.all([orders.queue({ status: TABS[tab].status, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE }), orders.queueSummary()]);
  } catch (error) {
    if (mine !== ask) return;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", () => load(true));
    return;
  }
  if (mine !== ask) return;
  drawTabs();
  render(
    box,
    result.items.length === 0
      ? html`<div class="card">${emptyState({ icon: "receipt_text", title: tab === 0 ? "لا طلبات جديدة الآن" : "لا طلبات هنا", hint: tab === 0 ? "تصلك الطلبات الجديدة هنا مع إشعار." : undefined })}</div>`
      : html`<div class="stack stack--sm">${result.items.map(card)}</div>`,
  );
  renderPager($("#pager"), { page, pageSize: PAGE_SIZE, total: result.total, bare: true }, (next) => {
    page = next;
    load(true);
  });
}

// ----------------------------------------------------------------------------- البداية

async function start() {
  render($("#gate"), loading());
  let pharmacy;
  try {
    pharmacy = await pharmacies.me();
  } catch (error) {
    render($("#gate"), errorState(error, { retry: true }));
    $("[data-action=retry]", $("#gate")).addEventListener("click", start);
    return;
  }
  if (pharmacy) {
    render($("#status"), openNowBadge(pharmacy));
    profileAlerts(pharmacy);
  }
  if (!(await activePharmacy($("#gate"), pharmacy))) return;
  $("#content").hidden = false;
  drawTabs();
  load(true);
  loadStock();
  setInterval(load, 20_000);
}

start();
