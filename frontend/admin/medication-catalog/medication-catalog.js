import { adminMedications } from "/api/admin/medication-catalog.js";
import { medications } from "/api/shared/medications.js";
import { $, cx, debounce, html, onAction, render } from "../../shared/dom-helpers.js";
import { count } from "../../shared/display-formats.js";
import { startPage } from "../../shared/page-layout.js";
import { categoryBadge, CATEGORY_OPTIONS } from "../../shared/medication-picker.js";
import { dosageForm } from "../../shared/arabic-labels.js";
import {
  badge, button, emptyState, errorState, iconButton, loading, onSwitch,
  renderPager, renderTabs, switchControl, toast,
} from "../../shared/ui-components.js";
import { openMedicationEditor } from "./medication-editor.js";
import { openStockMovements } from "./stock-movements.js";

await startPage("ADMIN");

const PAGE_SIZE = 25;
const TABS = [
  { key: "all", label: "الكل", query: {} },
  { key: "active", label: "النشطة", query: { status: "ACTIVE" } },
  { key: "inactive", label: "الموقوفة", query: { status: "INACTIVE" } },
  { key: "low_stock", label: "مخزونها منخفض", query: { low_stock: true }, tone: "amber" },
];
const number = new Intl.NumberFormat("en-US");

const params = new URLSearchParams(location.search);
let tab = params.get("stock") === "low" ? 3 : params.get("status") === "inactive" ? 2 : 0;
let page = 1;
let items = [];
let counts = {};
let requestNumber = 0;

function drawTabs() {
  renderTabs(
    $("#tabs"),
    TABS.map((t) => ({ label: t.label, count: counts[t.key], countTone: t.tone })),
    tab,
    (next) => {
      tab = next;
      page = 1;
      drawTabs();
      loadMedicationCatalog();
    },
  );
}

async function loadCounts() {
  try {
    counts = await adminMedications.adminSummary();
  } catch {
    counts = {};
  }
  drawTabs();
}

function stockCell(m) {
  return html`<div>
    <div class="cluster" style="--gap: 8px">
      <span class="${cx("strong num", m.is_low_stock && "qty--low")}">${number.format(m.stock_quantity)}</span>
      ${m.is_low_stock ? badge("amber", "منخفض") : ""}
    </div>
    <div class="tiny muted nowrap">التنبيه عند ${number.format(m.low_stock_threshold)}</div>
  </div>`;
}

async function loadMedicationCatalog() {
  const currentRequestNumber = ++requestNumber;
  const box = $("#list");
  render(box, loading());
  let result;
  try {
    result = await medications.search({
      q: $("#q").value.trim() || undefined,
      category: $("#category").value || undefined,
      include_inactive: true,
      ...TABS[tab].query,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    });
  } catch (error) {
    if (currentRequestNumber === requestNumber) render(box, html`<div class="card__body">${errorState(error)}</div>`);
    return;
  }
  if (currentRequestNumber !== requestNumber) return;
  items = result.items;
  if (items.length === 0) {
    const empty = { all: "لا نتائج", active: "لا أدوية نشطة هنا", inactive: "لا أدوية موقوفة", low_stock: "لا دواء مخزونه منخفض" };
    render(box, emptyState({ icon: TABS[tab].key === "low_stock" ? "package_check" : "search_x", title: empty[TABS[tab].key] }));
    render($("#pager"), "");
    return;
  }
  render(
    box,
    html`<div class="table-wrap">
      <table class="table table--hover table--stack">
        <thead><tr><th>الدواء</th><th>المادة الفعالة</th><th>التصنيف</th><th>مخزون الإدارة</th><th>الحالة</th><th></th></tr></thead>
        <tbody>
          ${items.map(
            (m, index) => html`<tr class="${m.is_active ? "" : "is-dim"}">
              <td class="cell-main">
                <bdi dir="ltr" class="semi">${m.brand_name} ${m.strength}</bdi>
                <div class="tiny muted">${[dosageForm[m.dosage_form], `العلبة ${count(m.pack_size, m.pack_unit)}`, m.manufacturer].filter(Boolean).join(" · ")}</div>
              </td>
              <td data-label="المادة الفعالة"><bdi dir="ltr">${m.generic_name}</bdi></td>
              <td data-label="التصنيف">${categoryBadge(m.category)}</td>
              <td class="nowrap" data-label="مخزون الإدارة">${stockCell(m)}</td>
              <td data-label="الحالة">
                <div class="cluster">
                  ${switchControl({ checked: Boolean(m.is_active), label: `تفعيل ${m.brand_name}`, action: "active", data: { index } })}
                  ${badge(m.is_active ? "green" : "coral", m.is_active ? "نشط" : "موقوف")}
                </div>
              </td>
              <td class="cell-actions">
                <div class="cluster cluster--tight" style="justify-content: flex-end">
                  ${button("المخزون", { size: "sm", variant: "soft", icon: "boxes", action: "stock", data: { index } })}
                  ${iconButton("pencil", "تعديل", { action: "edit", data: { index } })}
                </div>
              </td>
            </tr>`,
          )}
        </tbody>
      </table>
    </div>`,
  );
  renderPager($("#pager"), { page, pageSize: PAGE_SIZE, total: result.total }, (next) => {
    page = next;
    loadMedicationCatalog();
  });
}

function refreshCatalog() {
  loadCounts();
  loadMedicationCatalog();
}

onSwitch($("#list"), {
  active: async (input) => {
    const m = items[Number(input.dataset.index)];
    input.disabled = true;
    try {
      await adminMedications.update(m.id, { is_active: !m.is_active });
      toast.success(m.is_active ? "أُوقف الدواء: لا يظهر للمرضى ولا تضيفه الصيدليات" : "عاد الدواء نشطًا");
    } catch (error) {
      toast.error(error);
    }
    refreshCatalog();
  },
});

onAction($("#list"), {
  edit: (el) => openMedicationEditor({ medication: items[el.dataset.index], onSaved: refreshCatalog }),
  stock: (el) => openStockMovements(items[el.dataset.index], refreshCatalog),
});
$("#add").addEventListener("click", () => openMedicationEditor({ onSaved: refreshCatalog }));

render($("#category"), html`<option value="">كل التصنيفات</option>${CATEGORY_OPTIONS.map((o) => html`<option value="${o.value}">${o.label}</option>`)}`);
const reload = () => {
  page = 1;
  loadMedicationCatalog();
};
$("#q").addEventListener("input", debounce(reload, 300));
$("#category").addEventListener("change", reload);
drawTabs();
loadCounts();
loadMedicationCatalog();

if (params.get("new") !== null) {
  const request = params.get("request");
  history.replaceState(null, "", location.pathname);
  const [, brand = params.get("new"), strength = ""] = params.get("new").trim().match(/^(.*?)\s+(\d.*)$/) ?? [];
  openMedicationEditor({ prefill: { brand_name: brand, strength }, request, onSaved: refreshCatalog });
}
if (params.has("stock") || params.has("status")) history.replaceState(null, "", location.pathname);
