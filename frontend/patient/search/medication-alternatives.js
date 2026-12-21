import { $, $$, html, render } from "../../shared/dom-helpers.js";
import { count, formatDistance, formatMoney } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { badge, button } from "../../shared/ui-components.js";

function availabilityLine(item) {
  if (item.pharmacies.length === 0) {
    return html`<span class="small muted block">غير متوفر بهذه الكمية في أي صيدلية الآن</span>`;
  }
  const near = item.pharmacies.map((p) => `${p.name} (${formatDistance(p.distance_km)}، ${formatMoney(p.offer.unit_price, p.offer.currency)})`).join("، ");
  const more = item.pharmacies_total - item.pharmacies.length;
  return html`<span class="small block">${icon("store", 14)} أقرب الصيدليات المتوفر فيها: ${near}${more > 0 ? `، و${count(more, "pharmacy")} غيرها` : ""}</span>`;
}

export function renderAlternatives(result, selectMedication) {
  const box = $("#alternatives");
  if (!result || result.items.length === 0) {
    render(box, "");
    return;
  }
  render(
    box,
    html`<div class="card">
      <div class="card__head">
        <div>
          <h3>بدائل بنفس التركيبة</h3>
          <div class="small muted">نفس المادة الفعالة وكميتها ونفس الشكل، باسم تجاري أو شركة أخرى. المسافات بخط مستقيم.</div>
        </div>
      </div>
      <div class="rows">
        ${result.items.map(
          (item, index) => html`<div class="row offer">
            <span class="result">
              <span class="tile tile--violet">${icon("pill", 20)}</span>
              <span>
                <span class="cluster cluster--tight"><span class="semi"><bdi>${item.medication.brand_name} ${item.medication.strength}</bdi></span>${badge("violet", "دواء بديل")}</span>
                <span class="small muted block">${item.medication.manufacturer ? `${item.medication.manufacturer} · ` : ""}العلبة ${count(item.medication.pack_size, item.medication.pack_unit)}</span>
                ${availabilityLine(item)}
              </span>
            </span>
            <span class="offer__side">${item.pharmacies.length ? button("اختر هذا البديل", { size: "sm", variant: "soft", data: { alternative: index } }) : ""}</span>
          </div>`,
        )}
      </div>
    </div>`,
  );
  $$("[data-alternative]", box).forEach((el) =>
    el.addEventListener("click", () => {
      selectMedication(result.items[Number(el.dataset.alternative)].medication);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }),
  );
}
