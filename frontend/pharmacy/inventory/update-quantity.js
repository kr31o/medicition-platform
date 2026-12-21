import { inventory } from "/api/pharmacy/inventory.js";
import { medications } from "/api/shared/medications.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { count } from "../../shared/display-formats.js";
import { errorMessage } from "../../shared/arabic-labels.js";
import { button, field, openModal, selectField, setAlert, setBusy, toast } from "../../shared/ui-components.js";

const MOVEMENT_OPTIONS = [
  { value: "RESTOCK", label: "توريد (إضافة)" },
  { value: "ADJUSTMENT", label: "تسوية (جرد، تالف، منتهي الصلاحية)" },
];

export function stockError(error) {
  const available = error?.details?.available;
  return error?.code === "ADMIN_STOCK_SHORTAGE" && typeof available === "number"
    ? `${errorMessage(error)} المتوفر لدى الإدارة: ${available} علبة.`
    : errorMessage(error);
}

export function openQuantityDialog(item, onSaved) {
  let admin = null;
  const modal = openModal({
    title: `حركة مخزون — ${item.medication?.brand_name ?? ""}`,
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <div class="cluster" style="--gap: 18px">
        <p class="soft">عندك: <span class="semi">${count(item.quantity, "box")}</span></p>
        <p class="soft" data-slot="admin">لدى الإدارة: …</p>
      </div>
      ${selectField("نوع الحركة", "movement_type", MOVEMENT_OPTIONS, { value: "RESTOCK" })}
      ${field("عدد العلب المضافة", "quantity_delta", { type: "number" })}
    </div>`,
    footer: html`${button("إلغاء", { variant: "quiet", action: "cancel" })}${button("تسجيل", { variant: "primary", action: "save", disabled: true })}`,
  });
  const root = modal.root;
  const type = $("[name=movement_type]", root);
  const delta = $("[name=quantity_delta]", root);
  const save = $("[data-action=save]", root);

  function validateQuantity() {
    const restock = type.value === "RESTOCK";
    $("[data-field=quantity_delta] .field__label", root).textContent = restock ? "عدد العلب من مخزون الإدارة" : "التغيير (سالب للإنقاص)";
    const deltaHint = $("[data-field=quantity_delta] .field__hint", root);
    const value = Number(delta.value);
    const over = restock && admin !== null && value > admin;
    deltaHint.textContent = deltaHint.dataset.hint = restock ? (over ? `لدى الإدارة ${admin} علبة فقط.` : "") : "مثال: ‎-3 لثلاث علب تالفة. لا تمس مخزون الإدارة";
    $("[data-field=quantity_delta]", root).classList.toggle("has-error", over);
    save.disabled = !delta.value || value === 0 || !Number.isInteger(value) || (restock && value < 0) || over;
  }

  function showAdminStock(quantity) {
    admin = Number(quantity ?? 0);
    render($("[data-slot=admin]", root), html`لدى الإدارة: <span class="${admin === 0 ? "semi qty--low" : "semi"}">${count(admin, "box")}</span>`);
    validateQuantity();
  }

  medications.get(item.medication_id)
    .then((medication) => showAdminStock(medication.stock_quantity))
    .catch(() => render($("[data-slot=admin]", root), ""));
  [type, delta].forEach((input) => input.addEventListener("input", validateQuantity));
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  save.addEventListener("click", async () => {
    setBusy(save, true);
    let result;
    try {
      result = await inventory.move(item.id, {
        movement_type: type.value,
        quantity_delta: Number(delta.value),
      });
    } catch (error) {
      setBusy(save, false);
      setAlert($("[data-slot=error]", root), "error", stockError(error));
      if (typeof error?.details?.available === "number") {
        showAdminStock(error.details.available);
      }
      return;
    }
    toast.success(`الكمية الآن ${count(result.item.quantity, "box")}`);
    modal.close();
    onSaved();
  });
  validateQuantity();
}
