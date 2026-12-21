import { inventory } from "/api/pharmacy/inventory.js";
import { $, debounce, html, onAction, render } from "../../shared/dom-helpers.js";
import { startPage } from "../../shared/page-layout.js";
import { categoryBadge, CATEGORY_OPTIONS } from "../../shared/medication-picker.js";
import { badge, button, emptyState, errorState, iconButton, loading, renderPager } from "../../shared/ui-components.js";
import { activePharmacy } from "../profile/pharmacy-access.js";
import { openAddMedications } from "./add-medications.js";
import { priceCell, thresholdCell, bindItemSettings } from "./item-settings.js";
import { openQuantityDialog } from "./update-quantity.js";
import { openStockHistory } from "./stock-history.js";

await startPage("PHARMACY");

const PAGE_SIZE = 25;
const list = $("#list");
let page = 1;
let items = [];
let requestNumber = 0;

function inventoryRow(item) {
  const m = item.medication;
  return html`<tr class="${item.is_available ? "" : "is-stopped"}">
    <td class="cell-main">
      <div class="semi">${m ? html`<bdi>${m.brand_name} ${m.strength}</bdi>` : "—"}</div>
      <div class="tiny muted">${[m?.generic_name, m?.manufacturer].filter(Boolean).join(" · ")}</div>
      ${m?.category ? html`<div style="margin-top: 4px">${categoryBadge(m.category)}</div>` : ""}
    </td>
    <td data-label="الكمية">
      <div>
        <div class="cluster" style="--gap: 8px">
          <span class="${item.is_low_stock ? "strong qty--low num" : "strong num"}">${item.quantity}</span>
          ${item.is_low_stock ? badge("amber", "منخفض") : ""}
        </div>
        ${thresholdCell(item)}
      </div>
    </td>
    <td data-label="سعر العلبة">${priceCell(item)}</td>
    <td data-label="الحالة">
      <div class="stop-cell">
        ${item.is_available ? badge("green", "معروض للمرضى") : badge("coral", "موقوف")}
        ${button(item.is_available ? "إيقاف" : "تفعيل", {
          size: "sm",
          variant: item.is_available ? "danger-outline" : "soft",
          icon: item.is_available ? "circle_pause" : "play",
          title: item.is_available ? "يختفي عن المرضى ولا يُطلب" : "يعود ظاهرًا للمرضى",
          action: "toggle",
          data: { id: item.id },
        })}
      </div>
    </td>
    <td class="nowrap cell-actions">
      ${iconButton("arrow_up_down", "توريد أو تسوية", { action: "move", data: { id: item.id } })}
      ${iconButton("history", "سجل الحركات", { action: "history", data: { id: item.id } })}
    </td>
  </tr>`;
}

function drawTable(total) {
  const filtered = $("#q").value.trim() || $("#low-only").checked || $("#category").value;
  if (items.length === 0) {
    render(list, emptyState({ icon: "boxes", title: filtered ? "لا نتائج" : "المخزون فارغ", hint: "أضف الأدوية التي تبيعها ليجدها المرضى القريبون." }));
    render($("#pager"), "");
    return;
  }
  render(
    list,
    html`<div class="table-wrap">
      <table class="table table--hover table--stack">
        <thead><tr><th>الدواء</th><th>الكمية</th><th>سعر العلبة</th><th>الحالة</th><th></th></tr></thead>
        <tbody>${items.map(inventoryRow)}</tbody>
      </table>
    </div>`,
  );
  renderPager($("#pager"), { page, pageSize: PAGE_SIZE, total }, (next) => {
    page = next;
    loadInventory(true);
  });
}

async function loadInventory(fresh = false) {
  const currentRequestNumber = ++requestNumber;
  if (fresh) render(list, loading());
  const q = $("#q").value.trim();
  const category = $("#category").value;
  let result;
  try {
    result = await inventory.list({
      q: q || undefined,
      category: category || undefined,
      low_stock: $("#low-only").checked || undefined,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    });
  } catch (error) {
    if (currentRequestNumber !== requestNumber) return;
    render(list, html`<div class="card__body">${errorState(error, { retry: true })}</div>`);
    $("[data-action=retry]", list).addEventListener("click", () => loadInventory(true));
    return;
  }
  if (currentRequestNumber !== requestNumber) return;
  items = result.items;
  drawTable(result.total);
}

const itemOf = (el) => items.find((item) => item.id === el.dataset.id);

if (await activePharmacy($("#gate"))) {
  $("#add").addEventListener("click", () => openAddMedications(loadInventory));
  bindItemSettings(list, itemOf, loadInventory);
  onAction(list, {
    move: (el) => openQuantityDialog(itemOf(el), loadInventory),
    history: (el) => openStockHistory(itemOf(el)),
  });

  render($("#category"), html`<option value="">كل التصنيفات</option>${CATEGORY_OPTIONS.map((o) => html`<option value="${o.value}">${o.label}</option>`)}`);
  const reload = () => {
    page = 1;
    loadInventory(true);
  };
  $("#q").addEventListener("input", debounce(reload, 300));
  $("#category").addEventListener("change", reload);
  $("#low-only").addEventListener("change", reload);
  $("#low-only").checked = new URLSearchParams(location.search).get("low") === "1";
  $("#content").hidden = false;
  loadInventory(true);
}
