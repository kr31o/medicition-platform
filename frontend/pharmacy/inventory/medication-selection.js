import { $, cx, html, raw } from "../../shared/dom-helpers.js";
import { count, currencyLabel } from "../../shared/display-formats.js";
import { alternativeOf, medicationLabel } from "../../shared/medication-picker.js";
import { badge } from "../../shared/ui-components.js";

export const adminStock = (medication) => Number(medication?.stock_quantity ?? 0);

function selectionError(line) {
  const quantity = Number(line.quantity);
  if (!line.quantity || !Number.isInteger(quantity) || quantity < 0) return "اكتب عدد علب صحيحًا.";
  if (quantity > adminStock(line.medication)) return `لدى الإدارة ${adminStock(line.medication)} علبة فقط.`;
  if (line.unit_price === "" || Number(line.unit_price) < 0) return "اكتب سعر العلبة لكل دواء مختار.";
  return "";
}

export function renderSelection(root, chosen) {
  const save = $("[data-action=save]", root);
  const summary = $("[data-slot=summary]", root);
  const amount = count(chosen.size, "medication");
  let firstError = "";
  for (const [id, line] of chosen) {
    const message = selectionError(line);
    if (message && !firstError) firstError = message;
    const hint = $(`[data-error="${id}"]`, root);
    if (hint) hint.textContent = message;
  }
  save.disabled = !chosen.size || Boolean(firstError);
  save.textContent = chosen.size ? `إضافة ${amount}` : "إضافة";
  summary.textContent = !chosen.size ? "علّم الأدوية التي تريد إضافتها" : firstError || `المختار: ${amount}`;
}

export function medicationRow(m, of, line, inStock) {
  const empty = adminStock(m) === 0;
  return html`<div class="${cx("pick", line && "is-picked", of && "is-alt")}" data-row="${m.id}">
    <label class="pick__main">
      <input type="checkbox" data-pick="${m.id}"${line ? raw(" checked") : ""}${inStock || empty ? raw(" disabled") : ""}>
      <span>
        ${of ? alternativeOf(of) : ""}
        <span class="semi block">${medicationLabel(m)}</span>
        <span class="tiny muted block">${m.generic_name}${m.manufacturer ? ` · ${m.manufacturer}` : ""}</span>
        ${inStock ? "" : html`<span class="${cx("tiny block", empty ? "qty--low" : "soft")}">${empty ? "نفد من مخزون الإدارة" : `لدى الإدارة: ${adminStock(m)} علبة`}</span>`}
      </span>
    </label>
    ${inStock
      ? badge("neutral", "في مخزونك")
      : line
        ? html`<div class="pick__inputs">
            <label class="pick__input"><span class="tiny soft">عدد العلب</span><input class="input input--sm" type="number" min="0" max="${adminStock(m)}" step="1" data-qty="${m.id}" value="${line.quantity}" aria-label="عدد العلب"></label>
            <label class="pick__input"><span class="tiny soft">سعر العلبة (${currencyLabel()})</span><input class="input input--sm" type="number" min="0" step="any" data-price="${m.id}" value="${line.unit_price}" aria-label="سعر العلبة"></label>
          </div>`
        : ""}
    <span class="field__hint pick__error" data-error="${m.id}"></span>
  </div>`;
}
