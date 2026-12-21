import { inventory } from "/api/pharmacy/inventory.js";
import { orders } from "/api/pharmacy/orders.js";
import { pharmacies } from "/api/pharmacy/profile.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { count, formatMoney, relativeTime } from "../../shared/display-formats.js";
import { openNowBadge } from "../../shared/pharmacy-hours.js";
import { icon } from "../../shared/icons.js";
import { startPage } from "../../shared/page-layout.js";
import { isPrescription, orderStatusBadge, prescriptionBadge } from "../../shared/order-components.js";
import { alertBox, button, emptyState, errorState, loading, renderPager, renderTabs } from "../../shared/ui-components.js";
import { activePharmacy, hasOwnPoint } from "../profile/pharmacy-access.js";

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
let requestNumber = 0;

const alerts = { profile: "", stock: "" };

function drawAlerts() {
  const box = $("#alerts");
  box.hidden = !(alerts.profile || alerts.stock);
  render(box, html`${alerts.profile}${alerts.stock}`);
}

function profileAlerts(pharmacy) {
  const needsLocation = !hasOwnPoint(pharmacy);
  const needsHours = !pharmacy.opening_hours;
  let message = "";
  let label = "";
  if (needsLocation && needsHours) {
    message = "حدّد موقع الصيدلية وساعات دوامها ليعرف المرضى أين ومتى يمكنهم زيارتك.";
    label = "إكمال ملف الصيدلية";
  } else if (needsLocation) {
    message = `يظهر موقع الصيدلية في مركز ${pharmacy.city}. حدّد مكانها على الخريطة لحساب المسافة بدقة.`;
    label = "تحديد المكان";
  } else if (needsHours) {
    message = "أضف ساعات الدوام ليعرف المرضى متى تفتح الصيدلية.";
    label = "إضافة الدوام";
  }
  alerts.profile = message
    ? alertBox("warning", message, { action: button(label, { size: "sm", href: "/pharmacy/profile" }) })
    : "";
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
    alerts.stock = alertBox("warning", "أضف الأدوية المتوفرة لتظهر صيدليتك في نتائج البحث عنها.", {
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

function drawTabs() {
  const badges = [counts.PENDING, counts.IN_REVIEW, counts.QUOTED, 0, 0];
  renderTabs(
    $("#tabs"),
    TABS.map((t, i) => ({ label: t.label, count: badges[i], countTone: i < 2 ? "alert" : undefined })),
    tab,
    (next) => {
      tab = next;
      page = 1;
      drawTabs();
      loadPharmacyOrders(true);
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

async function loadPharmacyOrders(fresh = false) {
  const currentRequestNumber = ++requestNumber;
  const box = $("#list");
  if (fresh) {
    render(box, loading());
    render($("#pager"), "");
  }
  let result;
  try {
    [result, counts] = await Promise.all([orders.queue({ status: TABS[tab].status, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE }), orders.queueSummary()]);
  } catch (error) {
    if (currentRequestNumber !== requestNumber) return;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", () => loadPharmacyOrders(true));
    return;
  }
  if (currentRequestNumber !== requestNumber) return;
  drawTabs();
  render(
    box,
    result.items.length === 0
      ? html`<div class="card">${emptyState({ icon: "receipt_text", title: tab === 0 ? "لا طلبات جديدة الآن" : "لا طلبات هنا", hint: tab === 0 ? "تصلك الطلبات الجديدة هنا مع إشعار." : undefined })}</div>`
      : html`<div class="stack stack--sm">${result.items.map(card)}</div>`,
  );
  renderPager($("#pager"), { page, pageSize: PAGE_SIZE, total: result.total, bare: true }, (next) => {
    page = next;
    loadPharmacyOrders(true);
  });
}

async function startOrdersPage() {
  render($("#gate"), loading());
  let pharmacy;
  try {
    pharmacy = await pharmacies.me();
  } catch (error) {
    render($("#gate"), errorState(error, { retry: true }));
    $("[data-action=retry]", $("#gate")).addEventListener("click", startOrdersPage);
    return;
  }
  if (pharmacy) {
    render($("#status"), openNowBadge(pharmacy));
    profileAlerts(pharmacy);
  }
  if (!(await activePharmacy($("#gate"), pharmacy))) return;
  $("#content").hidden = false;
  drawTabs();
  loadPharmacyOrders(true);
  loadStock();
  setInterval(loadPharmacyOrders, 20_000);
}

startOrdersPage();
