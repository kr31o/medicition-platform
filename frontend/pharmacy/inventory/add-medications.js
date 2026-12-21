import { inventory } from "/api/pharmacy/inventory.js";
import { medications } from "/api/shared/medications.js";
import { $, debounce, html, render } from "../../shared/dom-helpers.js";
import { count } from "../../shared/display-formats.js";
import { renderCategoryChips, withAlternatives } from "../../shared/medication-picker.js";
import { fieldErrors } from "../../shared/arabic-labels.js";
import { button, emptyState, errorState, field, loading, openModal, setAlert, setBusy, toast } from "../../shared/ui-components.js";
import { adminStock, medicationRow, renderSelection } from "./medication-selection.js";
import { stockError } from "./update-quantity.js";

async function getStockedMedicationIds() {
  const ids = new Set();
  for (let offset = 0; ; offset += 100) {
    const result = await inventory.list({ limit: 100, offset });
    result.items.forEach((item) => ids.add(item.medication_id));
    if (offset + 100 >= result.total) return ids;
  }
}

export async function openAddMedications(onAdded) {
  const chosen = new Map();
  let stocked = new Set();
  let category = "";
  let found = [];
  let shown = [];
  const expanded = new Set();
  let requestNumber = 0;

  const modal = openModal({
    title: "إضافة أدوية من مخزون الإدارة",
    size: "lg",
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <div data-slot="chips"></div>
      ${field("ابحث بالاسم", "q", { placeholder: "الاسم التجاري أو المادة الفعالة", icon: "search", hint: "البحث بالاسم في كل التصنيفات، ومع كل دواء بدائله بنفس التركيبة" })}
      <div class="pick-list rows" data-slot="list">${loading()}</div>
    </div>`,
    footer: html`<span class="grow small soft pick-summary" data-slot="summary"></span>${button("إلغاء", { variant: "quiet", action: "cancel" })}${button("إضافة", { variant: "primary", action: "save", disabled: true })}`,
  });
  const root = modal.root;
  const list = $("[data-slot=list]", root);
  const save = $("[data-action=save]", root);
  const query = $("[name=q]", root);

  function drawList() {
    const rows = query.value.trim() ? withAlternatives(found, { expanded }) : found.map((medication) => ({ medication, of: null }));
    shown = rows.filter((r) => r.medication).map((r) => r.medication);
    render(
      list,
      rows.length
        ? rows.map((r) =>
            r.more
              ? html`<button type="button" class="alt-more" data-more="${r.of.id}">عرض كل بدائل <bdi>${r.of.brand_name} ${r.of.strength}</bdi> (+${r.more})</button>`
              : medicationRow(r.medication, r.of, chosen.get(r.medication.id), stocked.has(r.medication.id)),
          )
        : emptyState({
            icon: "search_x",
            title: "لا أدوية هنا",
            hint: query.value ? "جرّب اسمًا آخر أو تصنيفًا آخر. ليس في قائمة الأدوية؟ اطلب من الإدارة إضافته." : "",
            action: query.value.trim().length >= 2 ? button("اطلب إضافته", { variant: "soft", size: "sm", href: `/pharmacy/requests?type=NEW_MEDICATION&name=${encodeURIComponent(query.value.trim())}` }) : "",
          }),
    );
    renderSelection(root, chosen);
  }

  async function loadList() {
    const currentRequestNumber = ++requestNumber;
    render(list, loading());
    const items = [];
    try {
      const q = query.value.trim();
      for (let offset = 0; ; offset += 100) {
        const page = await medications.search({
          category: q ? undefined : category || undefined,
          q: q || undefined,
          with_alternatives: q ? true : undefined,
          limit: 100,
          offset,
        });
        if (currentRequestNumber !== requestNumber) return;
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) break;
      }
    } catch (error) {
      if (currentRequestNumber === requestNumber) render(list, errorState(error));
      return;
    }
    if (currentRequestNumber !== requestNumber) return;
    found = items;
    found.forEach((m) => {
      if (chosen.has(m.id)) chosen.get(m.id).medication = m;
    });
    expanded.clear();
    drawList();
  }

  list.addEventListener("click", (event) => {
    const more = event.target.closest("[data-more]");
    if (!more) return;
    expanded.add(more.dataset.more);
    drawList();
  });
  list.addEventListener("change", (event) => {
    const id = event.target.dataset.pick;
    if (!id) return;
    if (event.target.checked) {
      const medication = shown.find((m) => m.id === id);
      chosen.set(id, { medication, quantity: String(Math.min(10, adminStock(medication))), unit_price: "" });
    } else chosen.delete(id);
    drawList();
    if (event.target.checked) $(`[data-price="${id}"]`, list)?.focus();
  });
  list.addEventListener("input", (event) => {
    const id = event.target.dataset.qty ?? event.target.dataset.price;
    const line = id && chosen.get(id);
    if (!line) return;
    if (event.target.dataset.qty) line.quantity = event.target.value;
    else line.unit_price = event.target.value;
    renderSelection(root, chosen);
  });
  query.addEventListener("input", debounce(loadList, 250));
  $("[data-action=cancel]", root).addEventListener("click", modal.close);

  save.addEventListener("click", async () => {
    const lines = [...chosen.values()];
    setBusy(save, true);
    list.inert = true;
    setAlert($("[data-slot=error]", root), "error", "");
    try {
      await inventory.bulkCreate(
        lines.map((line) => ({ medication_id: line.medication.id, quantity: Number(line.quantity), unit_price: line.unit_price })),
      );
    } catch (error) {
      setBusy(save, false);
      list.inert = false;
      renderSelection(root, chosen);
      setAlert($("[data-slot=error]", root), "error", stockError(error));
      if (error?.code === "ADMIN_STOCK_SHORTAGE") loadList();
      Object.entries(fieldErrors(error)).forEach(([key, message]) => {
        const index = Number(key.match(/^items\[(\d+)\]/)?.[1]);
        const id = lines[index]?.medication.id;
        const hint = id && $(`[data-error="${id}"]`, list);
        if (hint) hint.textContent = message;
      });
      return;
    }
    toast.success(`أُضيف ${count(lines.length, "medication")} للمخزون`);
    modal.close();
    onAdded();
  });

  try {
    const [ids, categories] = await Promise.all([getStockedMedicationIds(), medications.categories()]);
    stocked = ids;
    const counts = Object.fromEntries(categories.map((c) => [c.category, c.medications]));
    category = categories.find((c) => c.medications > 0)?.category ?? "";
    const drawChips = () =>
      renderCategoryChips($("[data-slot=chips]", root), { value: category, counts }, (next) => {
        category = next;
        drawChips();
        loadList();
      });
    drawChips();
  } catch (error) {
    render(list, errorState(error));
    return;
  }
  loadList();
}
