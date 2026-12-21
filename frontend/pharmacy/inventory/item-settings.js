import { inventory } from "/api/pharmacy/inventory.js";
import { $, html, onAction, render } from "../../shared/dom-helpers.js";
import { formatMoney } from "../../shared/display-formats.js";
import { button, iconButton, toast } from "../../shared/ui-components.js";

export function priceCell(item) {
  return button(formatMoney(item.unit_price, item.currency), {
    size: "sm", variant: "quiet", title: "تعديل سعر العلبة", action: "edit-price", data: { id: item.id },
  });
}

export function thresholdCell(item) {
  return html`<button type="button" class="threshold-link tiny" title="تعديل حد التنبيه"
    data-action="edit-threshold" data-id="${item.id}">حد التنبيه ${item.low_stock_threshold}</button>`;
}

async function updateInventoryItem(item, changes, message, reload) {
  await inventory.update(item.id, changes);
  toast.success(message);
  await reload();
}

function editNumber(target, item, field, reload) {
  const isPrice = field === "unit_price";
  const label = isPrice ? "سعر العلبة" : "حد التنبيه";
  const kind = isPrice ? "price" : "threshold";
  const host = document.createElement("div");
  render(host, html`<form class="price-edit">
    <input class="input input--sm" type="number" name="${field}" min="0"
      max="${isPrice ? "99999.99" : "100000"}" step="${isPrice ? "any" : "1"}"
      aria-label="${label}" value="${item[field]}" required>
    ${iconButton("check", `حفظ ${label}`, { action: `save-${kind}` })}
    ${iconButton("x", "تراجع", { action: `cancel-${kind}` })}
  </form>`);
  const form = $("form", host);
  const input = $("input", form);
  const save = $(`[data-action=save-${kind}]`, form);
  const cancel = $(`[data-action=cancel-${kind}]`, form);
  target.replaceWith(form);
  input.focus();
  input.select();

  cancel.addEventListener("click", () => {
    form.replaceWith(target);
    target.focus();
  });
  save.addEventListener("click", () => form.requestSubmit());
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (save.disabled) return;
    save.disabled = cancel.disabled = true;
    try {
      const value = isPrice ? input.value : Number(input.value);
      await updateInventoryItem(item, { [field]: value }, `حُفظ ${label}`, reload);
    } catch (error) {
      save.disabled = cancel.disabled = false;
      toast.error(error);
    }
  });
}

export function bindItemSettings(list, itemOf, reload) {
  function edit(target, field) {
    const cancel = $(".price-edit [data-action^=cancel-]", list);
    if (cancel?.disabled) return;
    cancel?.click();
    editNumber(target, itemOf(target), field, reload);
  }

  onAction(list, {
    "edit-price": (target) => edit(target, "unit_price"),
    "edit-threshold": (target) => edit(target, "low_stock_threshold"),
    toggle: async (target) => {
      const item = itemOf(target);
      const available = !item.is_available;
      const message = available ? "عاد الدواء ظاهرًا للمرضى" : "أُوقف عرض الدواء للمرضى حتى تفعّله";
      target.disabled = true;
      try {
        await updateInventoryItem(item, { is_available: available }, message, reload);
      } catch (error) {
        target.disabled = false;
        toast.error(error);
      }
    },
  });
}
