import { orders } from "/api/pharmacy/orders.js";
import { mountOrderChat } from "../../shared/conversations.js";
import { $, $$, html, idFromPath, render } from "../../shared/dom-helpers.js";
import { count, formatDateTime, formatMoney } from "../../shared/display-formats.js";
import { startPage } from "../../shared/page-layout.js";
import { isPrescription, missingItemsBox, orderHistoryCard, orderItemsTable, orderStatusBadge, orderTrack } from "../../shared/order-components.js";
import { showPrescription } from "../../shared/prescription-viewer.js";
import { mountQuoteBuilder } from "./prescription-quote.js";
import { openDosePlanDialog } from "./dose-plan-dialog.js";
import { openDispenseDialog } from "./dispense-dialog.js";
import { orderAction } from "../../shared/arabic-labels.js";
import { alertBox, button, confirmDialog, errorState, loading, toast } from "../../shared/ui-components.js";
import { activePharmacy } from "../profile/pharmacy-access.js";

await startPage("PHARMACY");

const id = idFromPath();
let order = null;
let chatMounted = false;
let quoting = false;

function confirmOrderAction(action) {
  if (action === "dispense") {
    openDispenseDialog({
      order,
      onDone: (updated) => {
        order = updated;
        renderOrderDetails();
      },
    });
    return;
  }
  const prescription = isPrescription(order);
  confirmDialog({
    title: prescription ? "رفض الوصفة؟" : "رفض الطلب؟",
    message: "يُبلَّغ المريض بالرفض وسببه.",
    confirmLabel: orderAction[action],
    danger: true,
    reason: { label: "سبب الرفض (يراه المريض)", required: true },
    onConfirm: async (reason) => {
      try {
        order = await orders.pharmacyAction(id, action, reason || undefined);
        toast.success(prescription ? "رُفضت الوصفة" : "رُفض الطلب");
        renderOrderDetails();
      } catch (error) {
        toast.error(error);
        loadOrderDetails();
      }
    },
  });
}

function subtitle() {
  if (isPrescription(order) && order.items.length === 0) return `${formatDateTime(order.created_at)} · صورة وصفة`;
  return `${formatDateTime(order.created_at)} · ${count(order.items.length, "item")} · ${formatMoney(order.total_amount, order.currency)}`;
}

function stateNote() {
  if (order.status === "DISPENSED" && order.items.some((item) => item.dose_plan)) {
    return alertBox("info", "يراجع المريض المواعيد في «أدويتي». كل تغيير تقترحه يحتاج إلى موافقته.");
  }
  if (order.status === "QUOTED") return alertBox("info", "أُرسل العرض للمريض، وننتظر موافقته.");
  if (order.status === "PENDING" && isPrescription(order)) return alertBox("success", "وافق المريض على العرض.");
  return "";
}

function renderOrderDetails() {
  const primary = order.allowed_actions.filter((a) => a !== "reject" && a !== "quote");
  const prescription = isPrescription(order);
  render(
    $("#head"),
    html`<header class="page-head">
      <div>
        <h1>${prescription ? "وصفة" : "طلب"} ${order.patient?.name ?? ""}</h1>
        <div class="page-head__sub">${subtitle()}</div>
      </div>
      <div class="page-head__actions">
        ${orderStatusBadge(order.status)}
        ${order.allowed_actions.includes("reject") ? button(prescription ? "رفض الوصفة" : "رفض", { variant: "danger-outline", data: { act: "reject" } }) : ""}
        ${primary.map((action) => button(orderAction[action], { variant: "primary", data: { act: action } }))}
      </div>
    </header>`,
  );
  $$("[data-act]", $("#head")).forEach((el) => el.addEventListener("click", () => confirmOrderAction(el.dataset.act)));

  const reviewing = order.allowed_actions.includes("quote");
  quoting = reviewing;
  render(
    $("#order"),
    html`<div class="split split--wide">
      <div class="stack">
        <div class="card"><div class="card__body stack">${orderTrack(order)}${stateNote()}</div></div>
        ${reviewing ? html`<div id="quote"></div>` : ""}
        ${order.items.length
          ? html`<div class="card">
              ${orderItemsTable(order, { planButtons: order.status !== "PENDING" })}
              ${order.missing_items.length ? html`<div class="card__body">${missingItemsBox(order)}</div>` : ""}
            </div>`
          : ""}
        ${order.patient_note ? alertBox("info", `ملاحظة المريض: ${order.patient_note}`) : ""}
      </div>
      <div class="stack">
        ${order.prescription
          ? html`<div class="card"><div class="card__body stack stack--sm">
              <h3>صورة الوصفة</h3>
              <div id="rx"></div>
            </div></div>`
          : ""}
        ${orderHistoryCard(order)}
      </div>
    </div>`,
  );
  if (order.prescription) showPrescription($("#rx"), () => orders.pharmacyPrescription(id));
  if (reviewing) {
    mountQuoteBuilder($("#quote"), {
      order,
      onQuoted: (updated) => {
        order = updated;
        renderOrderDetails();
      },
    });
  }
  $$("[data-plan]", $("#order")).forEach((el) =>
    el.addEventListener("click", () =>
      openDosePlanDialog({
        order,
        item: order.items.find((i) => i.id === el.dataset.plan),
        onSaved: (updated) => {
          order = updated;
          renderOrderDetails();
        },
      }),
    ),
  );

  if (!chatMounted) {
    chatMounted = true;
    mountOrderChat($("#chat"), { orderId: id, role: "PHARMACY" });
  }
}

async function loadOrderDetails(first = false) {
  if (first) render($("#order"), loading());
  try {
    const next = await orders.pharmacyGet(id);
    if (order && JSON.stringify(next) === JSON.stringify(order)) return;
    if (quoting && order && next.status === order.status) return;
    order = next;
  } catch (error) {
    if (!first) return;
    render($("#order"), errorState(error, { retry: true }));
    $("[data-action=retry]", $("#order")).addEventListener("click", () => loadOrderDetails(true));
    return;
  }
  renderOrderDetails();
}

if (await activePharmacy($("#gate"))) {
  $("#content").hidden = false;
  loadOrderDetails(true);
  setInterval(loadOrderDetails, 20_000);
}
