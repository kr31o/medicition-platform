import { orders } from "/api/pharmacy/orders.js";
import { $, html } from "../../shared/dom-helpers.js";
import { count } from "../../shared/display-formats.js";
import { button, openModal, setAlert, setBusy, switchControl, toast } from "../../shared/ui-components.js";
import { mountDoseForm, planError } from "./dose-plan-dialog.js";

export function openDispenseDialog({ order, onDone }) {
  const forms = new Map();
  const modal = openModal({
    title: "قبول وصرف",
    kind: "drawer",
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <p class="small muted">تُخصم الكميات من مخزونك الآن، ولا يمكن التراجع بعد الصرف. يراجع المريض المواعيد المقترحة لكل دواء. تبدأ التذكيرات بعد موافقته فقط.</p>
      ${order.items.map(
        (item) => html`<section class="dispense-item" data-item="${item.id}">
          <div class="between dispense-item__head">
            <div>
              <div class="semi" dir="auto">${item.brand_name} ${item.strength}</div>
              <div class="tiny muted">${count(item.quantity, "box")}</div>
            </div>
            <div class="cluster cluster--tight">${switchControl({ checked: true, label: `مواعيد ${item.brand_name}`, data: { "plan-on": item.id } })}<span class="small">اقتراح مواعيد</span></div>
          </div>
          <div data-slot="form"></div>
        </section>`,
      )}
    </div>`,
    footer: html`<span class="grow"></span>${button("إلغاء", { variant: "quiet", action: "cancel" })}${button("قبول وصرف", { variant: "primary", icon: "check", action: "dispense" })}`,
  });
  const root = modal.root;
  const go = $("[data-action=dispense]", root);
  const errorBox = $("[data-slot=error]", root);
  $("[data-action=cancel]", root).addEventListener("click", modal.close);

  const refresh = () => (go.disabled = [...forms.entries()].some(([id, f]) => isOn(id) && !f.valid()));
  const isOn = (id) => $(`[data-plan-on="${id}"]`, root).checked;

  for (const item of order.items) {
    const section = $(`[data-item="${item.id}"]`, root);
    const slot = $("[data-slot=form]", section);
    forms.set(item.id, mountDoseForm(slot, { item, onValidity: refresh }));
    const toggle = $(`[data-plan-on="${item.id}"]`, section);
    const sync = () => {
      slot.hidden = !toggle.checked;
      refresh();
    };
    toggle.addEventListener("change", sync);
    sync();
  }

  go.addEventListener("click", async () => {
    const plans = {};
    for (const item of order.items) {
      if (isOn(item.id)) plans[item.id] = forms.get(item.id).read();
      else if (item.dose_plan) plans[item.id] = null;
    }
    setBusy(go, true);
    let updated;
    try {
      updated = await orders.dispense(order.id, plans);
    } catch (error) {
      setBusy(go, false);
      setAlert(errorBox, "error", planError(error));
      errorBox.scrollIntoView({ block: "nearest" });
      return;
    }
    const planned = Object.values(plans).filter(Boolean).length;
    toast.success(planned ? "صُرف الطلب وأُرسلت المواعيد للمريض للموافقة عليها" : "قُبل الطلب وصُرف، وخُصمت الكميات من المخزون");
    modal.close();
    onDone?.(updated);
  });
  return modal;
}
