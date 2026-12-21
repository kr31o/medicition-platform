import { adminMedications } from "/api/admin/medication-catalog.js";
import { $, cx, html, render } from "../../shared/dom-helpers.js";
import { formatDateTime } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { adminMovementType, errorMessage } from "../../shared/arabic-labels.js";
import {
  button, errorState, field, loading, openModal, setAlert, setBusy, toast, wireSegmented,
} from "../../shared/ui-components.js";

const number = new Intl.NumberFormat("en-US");
const boxes = (n) => `${number.format(n)} علبة`;
const MOVES = {
  RESTOCK: { label: "زيادة", icon: "plus", field: "عدد العلب المضافة", min: 1, done: "زاد المخزون" },
  WITHDRAWAL: { label: "نقص", icon: "minus", field: "عدد العلب المسحوبة", min: 1, done: "نقص المخزون" },
  COUNT: { label: "جرد", icon: "clipboard_check", field: "العدد الموجود فعلًا", min: 0, done: "سُجّل الجرد" },
};
const HISTORY_SIZE = 15;

export function openStockMovements(medication, onSaved) {
  let current = medication;
  let type = "RESTOCK";
  let shown = [];
  const modal = openModal({
    kind: "drawer",
    title: html`مخزون <bdi>${medication.brand_name} ${medication.strength}</bdi>`,
    body: html`<div class="stack">
      <div class="stock-now" data-slot="now"></div>
      <div class="stack stack--sm">
        <div data-slot="error" hidden></div>
        <div class="segmented segmented--block" role="group" aria-label="نوع الحركة" data-slot="type">
          ${Object.entries(MOVES).map(
            ([key, m]) => html`<button type="button" class="${cx("segmented__item", key === type && "is-active")}" aria-pressed="${key === type}" data-value="${key}">${icon(m.icon, 17)}${m.label}</button>`,
          )}
        </div>
        <div class="grid grid--2 grid--keep">
          ${field(MOVES.RESTOCK.field, "quantity", { type: "number", min: 1, step: 1 })}
          ${field("ملاحظة (اختيارية)", "note", { maxLength: 255, placeholder: "مثل: شحنة جديدة" })}
        </div>
        <div>${button("حفظ", { variant: "primary", action: "move", disabled: true })}</div>
      </div>
      <div class="stack stack--sm">
        <h3>السجل</h3>
        <div data-slot="history">${loading()}</div>
        <div data-slot="more"></div>
      </div>
    </div>`,
  });
  const root = modal.root;
  const quantity = $("[name=quantity]", root);
  const note = $("[name=note]", root);
  const go = $("[data-action=move]", root);
  const errorBox = $("[data-slot=error]", root);

  function drawNow() {
    render(
      $("[data-slot=now]", root),
      html`<div class="${cx("stock-now__box", current.is_low_stock && "is-low")}">
        <span class="small soft">لدى الإدارة الآن</span>
        <span class="stock-now__qty num">${number.format(current.stock_quantity)} <span class="small">علبة</span></span>
        <span class="tiny ${current.is_low_stock ? "" : "muted"}">${current.is_low_stock ? "منخفض: " : ""}التنبيه عند ${number.format(current.low_stock_threshold)} علبة</span>
      </div>`,
    );
  }

  function refresh() {
    const value = Number(quantity.value);
    const move = MOVES[type];
    go.disabled =
      quantity.value === "" ||
      !Number.isInteger(value) ||
      value < move.min ||
      (type === "WITHDRAWAL" && value > current.stock_quantity) ||
      (type === "COUNT" && value === current.stock_quantity);
  }

  wireSegmented($("[data-slot=type]", root), (next) => {
    type = next;
    const move = MOVES[type];
    $("[data-field=quantity] .field__label", root).textContent = move.field;
    quantity.min = String(move.min);
    const hint = $("[data-field=quantity] .field__hint", root);
    hint.textContent = hint.dataset.hint = type === "WITHDRAWAL" ? `الحد الأعلى ${number.format(current.stock_quantity)}` : "";
    setAlert(errorBox, "error", "");
    refresh();
    quantity.focus();
  });
  quantity.addEventListener("input", refresh);

  function historyRow(m) {
    const plus = m.quantity_delta > 0;
    const who = m.pharmacy ? m.pharmacy.name : m.note;
    return html`<div class="move-row">
      <span class="${cx("tile tile--sm", plus ? "tile--green" : "tile--coral")}">${icon(plus ? "plus" : "minus", 16)}</span>
      <div class="move-row__main">
        <div class="semi">${adminMovementType[m.movement_type] ?? m.movement_type}${who ? html` <span class="soft" dir="auto">· ${who}</span>` : ""}</div>
        <div class="tiny muted">${formatDateTime(m.created_at)} · بعدها ${number.format(m.quantity_after)}</div>
      </div>
      <bdi dir="ltr" class="${cx("strong num", plus ? "delta-plus" : "delta-minus")}">${plus ? "+" : ""}${number.format(m.quantity_delta)}</bdi>
    </div>`;
  }

  async function loadHistory(fresh = true) {
    let result;
    try {
      result = await adminMedications.stockMovements(current.id, { limit: HISTORY_SIZE, offset: fresh ? 0 : shown.length });
    } catch (error) {
      render($("[data-slot=history]", root), errorState(error));
      return;
    }
    shown = fresh ? result.items : [...shown, ...result.items];
    render(
      $("[data-slot=history]", root),
      shown.length ? html`<div class="move-list">${shown.map(historyRow)}</div>` : html`<p class="small muted">لا حركات بعد.</p>`,
    );
    render($("[data-slot=more]", root), shown.length < result.total ? button("المزيد", { size: "sm", variant: "quiet", action: "more" }) : "");
    $("[data-action=more]", root)?.addEventListener("click", () => loadHistory(false));
  }

  go.addEventListener("click", async () => {
    setBusy(go, true);
    let result;
    try {
      result = await adminMedications.stockMove(current.id, {
        movement_type: type,
        quantity: Number(quantity.value),
        ...(note.value.trim() ? { note: note.value.trim() } : {}),
      });
    } catch (error) {
      setBusy(go, false);
      refresh();
      setAlert(errorBox, "error", errorMessage(error));
      return;
    }
    setBusy(go, false);
    current = result.medication;
    quantity.value = "";
    note.value = "";
    setAlert(errorBox, "error", "");
    refresh();
    drawNow();
    toast.success(`${MOVES[type].done}: ${boxes(current.stock_quantity)}`);
    loadHistory();
    onSaved();
  });

  drawNow();
  refresh();
  loadHistory();
}
