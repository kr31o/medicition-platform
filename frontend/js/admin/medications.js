/**
 * الأدوية (للأدمن): قائمة الأدوية، و[قرار المستخدم] مخزون الإدارة الذي تضيف منه الصيدليات.
 *
 * - قوائم: الكل، النشطة، الموقوفة، ومخزونها منخفض (?stock=low من إشعار «مخزون الإدارة منخفض»).
 * - لكل دواء لوح «المخزون»: زيادة أو نقص أو جرد، وسجل الحركات ومنها ما أخذته كل صيدلية.
 * - دواء جديد يبدأ بكمية أولى (5000 علبة) وحد تنبيه (500)، والحد يتغير من «تعديل».
 * - ?new=<اسم>&request=<id> من «طلبات للإدارة»: نافذة الإضافة بالاسم، وبعد الحفظ يُعلَّم الطلب «تمت المعالجة».
 */

import { medicationRequests, medications } from "../shared/api.js";
import { $, cx, debounce, html, onAction, render } from "../shared/dom.js";
import { count, formatDateTime } from "../shared/format.js";
import { icon } from "../shared/icons.js";
import { startPage } from "../shared/layout.js";
import { categoryBadge, CATEGORY_OPTIONS } from "../shared/medication.js";
import { adminMovementType, dosageForm, errorMessage, fieldErrors, packUnit } from "../shared/text.js";
import {
  badge,
  button,
  emptyState,
  errorState,
  field,
  iconButton,
  loading,
  onSwitch,
  openModal,
  renderPager,
  renderTabs,
  selectField,
  setAlert,
  setBusy,
  showFieldErrors,
  switchControl,
  toast,
  wireSegmented,
} from "../shared/ui.js";

await startPage("ADMIN");

const PAGE_SIZE = 25;
const FIELDS = ["brand_name", "generic_name", "strength", "dosage_form", "category", "manufacturer", "pack_size", "pack_unit", "description", "low_stock_threshold"];
// حقلان اختياريان: فارغان لا يُرسلان عند الإضافة، ويُرسلان null عند التعديل ليُمسحا.
const OPTIONAL = ["manufacturer", "description"];
const NUMBERS = ["stock_quantity", "low_stock_threshold"];
const REQUIRED = ["brand_name", "generic_name", "strength", "pack_size", "category", "low_stock_threshold"];
const FORM_OPTIONS = Object.entries(dosageForm).map(([value, label]) => ({ value, label }));
const UNIT_OPTIONS = Object.entries(packUnit).map(([value, label]) => ({ value, label }));
const TABS = [
  { key: "all", label: "الكل", query: {} },
  { key: "active", label: "النشطة", query: { status: "ACTIVE" } },
  { key: "inactive", label: "الموقوفة", query: { status: "INACTIVE" } },
  { key: "low_stock", label: "مخزونها منخفض", query: { low_stock: true }, tone: "amber" },
];
const number = new Intl.NumberFormat("en-US");
const boxes = (n) => `${number.format(n)} علبة`;

const params = new URLSearchParams(location.search);
let tab = params.get("stock") === "low" ? 3 : params.get("status") === "inactive" ? 2 : 0;
let page = 1;
let items = [];
let counts = {};
let ask = 0;

// ----------------------------------------------------------------------------- القوائم

function drawTabs() {
  renderTabs(
    $("#tabs"),
    TABS.map((t) => ({ label: t.label, count: counts[t.key], countTone: t.tone })),
    tab,
    (next) => {
      tab = next;
      page = 1;
      drawTabs();
      load();
    },
  );
}

async function loadCounts() {
  try {
    counts = await medications.adminSummary();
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

async function load() {
  const mine = ++ask;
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
    if (mine === ask) render(box, html`<div class="card__body">${errorState(error)}</div>`);
    return;
  }
  if (mine !== ask) return;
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
    load();
  });
}

function refreshAll() {
  loadCounts();
  load();
}

onSwitch($("#list"), {
  active: async (input) => {
    const m = items[Number(input.dataset.index)];
    input.disabled = true;
    try {
      await medications.update(m.id, { is_active: !m.is_active });
      toast.success(m.is_active ? "أُوقف الدواء: لا يظهر للمرضى ولا تضيفه الصيدليات" : "عاد الدواء نشطًا");
    } catch (error) {
      toast.error(error);
    }
    refreshAll();
  },
});

onAction($("#list"), {
  edit: (el) => openEditor(items[Number(el.dataset.index)]),
  stock: (el) => openStock(items[Number(el.dataset.index)]),
});
$("#add").addEventListener("click", () => openEditor(null));

// ----------------------------------------------------------------------------- إضافة وتعديل

/** نافذة دواء جديد أو تعديل دواء. prefill: قيم أولى (من طلب دواء جديد)، request: الطلب الذي يُعالَج بها. */
function openEditor(medication, { prefill = {}, request = null } = {}) {
  const value = (key, fallback = "") => String(medication?.[key] ?? prefill[key] ?? fallback);
  const modal = openModal({
    title: medication ? "تعديل دواء" : "دواء جديد",
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <div class="grid grid--2">
        ${field("الاسم التجاري", "brand_name", { value: value("brand_name"), dir: "ltr" })}
        ${field("المادة الفعالة", "generic_name", { value: value("generic_name"), dir: "ltr", placeholder: "Paracetamol + Caffeine", hint: "عدة مواد: افصل بينها بـ +" })}
        ${field("التركيز", "strength", { value: value("strength"), placeholder: "500 mg / 65 mg", dir: "ltr", hint: "كمية كل مادة بترتيب المواد نفسه" })}
        ${selectField("الشكل الدوائي", "dosage_form", FORM_OPTIONS, { value: value("dosage_form", "TABLET") })}
        ${field("عدد الوحدات في العلبة", "pack_size", { type: "number", value: value("pack_size"), min: 0.01, step: "any" })}
        ${selectField("وحدة العد", "pack_unit", UNIT_OPTIONS, { value: value("pack_unit", "TABLET") })}
      </div>
      ${selectField("التصنيف", "category", [{ value: "", label: "اختر التصنيف" }, ...CATEGORY_OPTIONS], {
        // دواء جديد يبدأ بلا تصنيف: الأدمن يختاره صراحة، فلا يدخل الكتالوج شيء تحت «أخرى» سهوًا.
        value: value("category"),
        required: true,
      })}
      ${field("الشركة المصنّعة", "manufacturer", { value: value("manufacturer"), placeholder: "مثل: يونيفارما", hint: "اختياري" })}
      ${field("وصف مختصر (الفئة الدوائية)", "description", { value: value("description"), multiline: true })}
      <div class="grid grid--2">
        ${medication
          ? html`<div class="field"><span class="field__label">مخزون الإدارة</span><div class="strong num" style="padding-block: 8px">${boxes(medication.stock_quantity)}</div><span class="field__hint">يتغير من «المخزون»</span></div>`
          : field("الكمية الأولى (علب)", "stock_quantity", { type: "number", value: "5000", min: 0, step: 1 })}
        ${field("حد التنبيه (علب)", "low_stock_threshold", { type: "number", value: value("low_stock_threshold", "500"), min: 0, step: 1, hint: "يصلك إشعار حين ينزل المخزون إليه" })}
      </div>
    </div>`,
    footer: html`${button("إلغاء", { variant: "quiet", action: "cancel" })}${button(medication ? "حفظ" : "إضافة الدواء", { variant: "primary", action: "save" })}`,
  });
  const root = modal.root;
  const save = $("[data-action=save]", root);
  const keys = medication ? FIELDS : [...FIELDS, "stock_quantity"];
  const form = () => Object.fromEntries(keys.map((key) => [key, $(`[name=${key}]`, root).value]));
  const refresh = () => (save.disabled = REQUIRED.some((key) => !form()[key]) || (!medication && form().stock_quantity === ""));
  root.addEventListener("input", refresh);
  root.addEventListener("change", refresh);
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  refresh();

  save.addEventListener("click", async () => {
    const values = form();
    NUMBERS.forEach((key) => {
      if (key in values) values[key] = Number(values[key]);
    });
    let request_;
    if (!medication) {
      OPTIONAL.forEach((key) => {
        if (!values[key].trim()) delete values[key];
      });
      request_ = medications.create(values);
    } else {
      // التعديل يرسل الحقول التي تغيّرت فقط.
      const changes = Object.fromEntries(FIELDS.filter((key) => String(values[key]) !== value(key)).map((key) => [key, values[key]]));
      OPTIONAL.forEach((key) => {
        if (key in changes && !changes[key].trim()) changes[key] = null;
      });
      request_ = medications.update(medication.id, changes);
    }
    setBusy(save, true);
    let saved;
    try {
      saved = await request_;
    } catch (error) {
      setBusy(save, false);
      refresh();
      setAlert($("[data-slot=error]", root), "error", errorMessage(error));
      showFieldErrors(root, fieldErrors(error));
      return;
    }
    modal.close();
    if (request) {
      try {
        await medicationRequests.resolve(request, `أُضيف الدواء إلى القائمة: ${saved.brand_name} ${saved.strength}`);
        toast.success("أُضيف الدواء، وأُبلغ صاحب الطلب");
      } catch (error) {
        toast.success("أُضيف الدواء");
        toast.error(error);
      }
    } else {
      toast.success(medication ? "حُفظ الدواء" : "أُضيف الدواء");
    }
    refreshAll();
  });
}

// ----------------------------------------------------------------------------- مخزون الإدارة

const MOVES = {
  RESTOCK: { label: "زيادة", icon: "plus", field: "عدد العلب المضافة", min: 1, done: "زاد المخزون" },
  WITHDRAWAL: { label: "نقص", icon: "minus", field: "عدد العلب المسحوبة", min: 1, done: "نقص المخزون" },
  COUNT: { label: "جرد", icon: "clipboard_check", field: "العدد الموجود فعلًا", min: 0, done: "سُجّل الجرد" },
};
const HISTORY_SIZE = 15;

/** [قرار المستخدم] لوح مخزون دواء: الكمية الآن، وحركة جديدة، والسجل. */
function openStock(medication) {
  let current = medication;
  let type = "RESTOCK";
  let shown = [];
  let total = 0;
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
      result = await medications.stockMovements(current.id, { limit: HISTORY_SIZE, offset: fresh ? 0 : shown.length });
    } catch (error) {
      render($("[data-slot=history]", root), errorState(error));
      return;
    }
    shown = fresh ? result.items : [...shown, ...result.items];
    total = result.total;
    render(
      $("[data-slot=history]", root),
      shown.length ? html`<div class="move-list">${shown.map(historyRow)}</div>` : html`<p class="small muted">لا حركات بعد.</p>`,
    );
    render($("[data-slot=more]", root), shown.length < total ? button("المزيد", { size: "sm", variant: "quiet", action: "more" }) : "");
    $("[data-action=more]", root)?.addEventListener("click", () => loadHistory(false));
  }

  go.addEventListener("click", async () => {
    setBusy(go, true);
    let result;
    try {
      result = await medications.stockMove(current.id, {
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
    refreshAll();
  });

  drawNow();
  refresh();
  loadHistory();
}

// ----------------------------------------------------------------------------- البداية

render($("#category"), html`<option value="">كل التصنيفات</option>${CATEGORY_OPTIONS.map((o) => html`<option value="${o.value}">${o.label}</option>`)}`);
const reload = () => {
  page = 1;
  load();
};
$("#q").addEventListener("input", debounce(reload, 300));
$("#category").addEventListener("change", reload);
drawTabs();
loadCounts();
load();

// من «طلبات للإدارة»: إضافة الدواء المطلوب باسمه، ثم يُعالَج الطلب.
if (params.get("new") !== null) {
  const request = params.get("request");
  history.replaceState(null, "", location.pathname);
  // «Zzzylomab 10 mg»: الاسم قبل أول رقم، والتركيز من الرقم.
  const [, brand = params.get("new"), strength = ""] = params.get("new").trim().match(/^(.*?)\s+(\d.*)$/) ?? [];
  openEditor(null, { prefill: { brand_name: brand, strength }, request: request || null });
}
if (params.has("stock") || params.has("status")) history.replaceState(null, "", location.pathname);
