/**
 * طلب واحد للصيدلية: «قبول وصرف» (يُخصم من المخزون فورًا)، أو رفض بسبب يراه المريض.
 *
 * [قرار المستخدم] طلب الوصفة: الصيدلي يقرأ صورة الوصفة، فيختار أدويتها من مخزونه ويكتب ما ليس
 * عنده، ويرسل العرض للمريض. بعد موافقة المريض يصرفه كأي طلب.
 * [قرار المستخدم] نافذة «قبول وصرف» فيها مواعيد كل صنف، فيُرسل الصرف والمواعيد معًا وتعمل عند
 * المريض فورًا. وفي أسفل الصفحة محادثة مع المريض.
 */

import { orders } from "../shared/api.js";
import { mountOrderChat } from "../shared/chat.js";
import { $, $$, html, idFromPath, render } from "../shared/dom.js";
import { count, formatDateTime, formatMoney } from "../shared/format.js";
import { startPage } from "../shared/layout.js";
import { isPrescription, missingItemsBox, orderHistoryCard, orderItemsTable, orderStatusBadge, orderTrack } from "../shared/orders.js";
import { mountQuoteBuilder, openDispenseDialog, openDosePlanDialog, showPrescription } from "../shared/prescriptions.js";
import { orderAction } from "../shared/text.js";
import { alertBox, button, confirmDialog, errorState, loading, toast } from "../shared/ui.js";
import { activePharmacy } from "./mine.js";

await startPage("PHARMACY");

const id = idFromPath();
let order = null;
let chatMounted = false;
// عرض الوصفة قيد الكتابة: لا يُمسح بالتحديث الدوري.
let quoting = false;

function ask(action) {
  if (action === "dispense") {
    openDispenseDialog({
      order,
      onDone: (updated) => {
        order = updated;
        draw();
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
        draw();
      } catch (error) {
        // ربما تغيّرت حالة الطلب في هذه الأثناء (ألغاه المريض مثلًا): نعرض حالته الآن.
        toast.error(error);
        load();
      }
    },
  });
}

function subtitle() {
  if (isPrescription(order) && order.items.length === 0) return `${formatDateTime(order.created_at)} · صورة وصفة`;
  return `${formatDateTime(order.created_at)} · ${count(order.items.length, "item")} · ${formatMoney(order.total_amount, order.currency)}`;
}

function stateNote() {
  if (order.status === "QUOTED") return alertBox("info", "أُرسل العرض للمريض، وننتظر موافقته.");
  if (order.status === "PENDING" && isPrescription(order)) return alertBox("success", "وافق المريض على العرض.");
  return "";
}

function draw() {
  // الخادم يحدد الإجراءات المسموحة في الحالة الحالية (allowed_actions).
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
  $$("[data-act]", $("#head")).forEach((el) => el.addEventListener("click", () => ask(el.dataset.act)));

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
        draw();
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
          draw();
        },
      }),
    ),
  );

  if (!chatMounted) {
    chatMounted = true;
    mountOrderChat($("#chat"), { orderId: id, role: "PHARMACY" });
  }
}

async function load(first = false) {
  if (first) render($("#order"), loading());
  try {
    const next = await orders.pharmacyGet(id);
    if (order && JSON.stringify(next) === JSON.stringify(order)) return;
    // الصيدلي يكتب عرض الوصفة: لا نمسح ما كتبه إلا إن تغيّرت حالة الطلب (ألغاه المريض مثلًا).
    if (quoting && order && next.status === order.status) return;
    order = next;
  } catch (error) {
    if (!first) return;
    render($("#order"), errorState(error, { retry: true }));
    $("[data-action=retry]", $("#order")).addEventListener("click", () => load(true));
    return;
  }
  draw();
}

if (await activePharmacy($("#gate"))) {
  $("#content").hidden = false;
  load(true);
  setInterval(load, 20_000);
}
