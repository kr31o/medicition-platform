import { inventory } from "/api/pharmacy/inventory.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { formatDateTime } from "../../shared/display-formats.js";
import { movementType } from "../../shared/arabic-labels.js";
import { errorState, loading, openModal } from "../../shared/ui-components.js";

export async function openStockHistory(item) {
  const drawer = openModal({ kind: "drawer", title: `سجل حركات ${item.medication?.brand_name ?? ""}`, body: loading() });
  const box = $(".modal__body", drawer.root);
  let movements;
  try {
    movements = (await inventory.movements(item.id, { limit: 50 })).items;
  } catch (error) {
    render(box, errorState(error));
    return;
  }
  render(
    box,
    movements.map(
      (m) => html`<div class="kv block">
        <div class="between">
          <span class="semi">${movementType[m.movement_type]}</span>
          <bdi dir="ltr" class="${m.quantity_delta > 0 ? "strong delta-plus num" : "strong delta-minus num"}">${m.quantity_delta > 0 ? `+${m.quantity_delta}` : m.quantity_delta}</bdi>
        </div>
        <div class="tiny muted">بعدها: ${m.quantity_after} · ${formatDateTime(m.created_at)}</div>
      </div>`,
    ),
  );
}
