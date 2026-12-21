import { pharmacies } from "/api/patient/pharmacies.js";
import { $, $$, debounce, html, render } from "../../shared/dom-helpers.js";
import { count, formatMoney } from "../../shared/display-formats.js";
import { alternativeOf, categoryBadge, categoryIcon, renderCategoryChips } from "../../shared/medication-picker.js";
import { dosageForm } from "../../shared/arabic-labels.js";
import { button, emptyState, errorState, loading, renderPager } from "../../shared/ui-components.js";
import { openOrderDialog } from "../orders/new-order-dialog.js";

const PAGE_SIZE = 50;
let pharmacy;
let hasProfile = false;
let category = "";
let page = 1;
let latestRequest = 0;
let hasResults = false;

function offerRow(item, index, of = null) {
  const m = item.medication;
  return html`<div class="${of ? "row offer is-alt" : "row offer"}">
    <span class="result">
      <span class="tile">${categoryIcon(m.category, 20)}</span>
      <span>
        ${of ? alternativeOf(of) : ""}
        <span class="semi block"><bdi>${m.brand_name} ${m.strength}</bdi></span>
        <span class="small muted block">${m.generic_name} · ${dosageForm[m.dosage_form] ?? m.dosage_form} · العلبة ${count(m.pack_size, m.pack_unit)}${m.manufacturer ? ` · ${m.manufacturer}` : ""}</span>
        ${categoryBadge(m.category)}
      </span>
    </span>
    <span class="offer__side">
      <span class="offer__price"><span class="price">${formatMoney(item.unit_price, item.currency)}</span><span class="tiny muted">للعلبة</span></span>
      ${button("اطلب", { size: "sm", variant: "primary", disabled: !hasProfile, data: { order: index } })}
    </span>
  </div>`;
}

function alternativesHere(groups, start = 0) {
  let index = start;
  return html`<div class="alternatives-here">
    <div class="card__head">
      <div>
        <h3>بدائل متوفرة هنا بنفس التركيبة</h3>
        <div class="small muted">نفس المادة الفعالة وكميتها ونفس الشكل، باسم تجاري أو شركة أخرى.</div>
      </div>
    </div>
    ${groups.map(
      (group) => html`<p class="alternatives-here__for small soft">بدل <bdi class="semi">${group.medication.brand_name} ${group.medication.strength}</bdi>:</p>
        <div class="rows">${group.offers.map((item) => offerRow(item, index++, group.medication))}</div>`,
    )}
  </div>`;
}

function bindOrders(box, offerItems) {
  $$("[data-order]", box).forEach((el) =>
    el.addEventListener("click", () => {
      const item = offerItems[Number(el.dataset.order)];
      openOrderDialog({
        pharmacy: { id: pharmacy.id, name: pharmacy.name },
        initial: { medication: item.medication, quantity: 1, unitPrice: item.unit_price, currency: item.currency },
      });
    }),
  );
}

function renderOffers(result) {
  const box = $("#offers");
  const q = $("#q").value.trim();
  const counts = result.categories ?? {};
  const shownCount = Object.values(counts).reduce((sum, n) => sum + n, 0);
  if (shownCount > 0) {
    renderCategoryChips($("#chips"), { value: category, counts }, (next) => {
      category = next;
      page = 1;
      loadOffers();
    });
  } else render($("#chips"), "");

  if (result.items.length === 0) {
    const groups = result.alternatives ?? [];
    const offerItems = groups.flatMap((group) => group.offers);
    render(
      box,
      q
        ? html`${emptyState({
            icon: "search_x",
            title: `«${q}» غير متوفر في هذه الصيدلية`,
            hint: groups.length ? "لا يوجد دواء بهذا الاسم متوفر هنا الآن، لكن له بدائل بنفس التركيبة متوفرة هنا (في الأسفل)." : "لا يوجد دواء بهذا الاسم متوفر في هذه الصيدلية الآن.",
            action: button("ابحث عنه في صيدليات أخرى", { variant: "soft", href: `/patient/search?q=${encodeURIComponent(q)}` }),
          })}
          ${groups.length ? alternativesHere(groups) : ""}`
        : emptyState({ icon: "store", title: "لا أدوية متوفرة في هذه الصيدلية الآن" }),
    );
    bindOrders(box, offerItems);
    return;
  }
  const groups = result.alternatives ?? [];
  const here = new Set(result.items.map((item) => item.medication.id));
  const rows = [];
  const offerItems = [];
  function addOffer(item, original = null) {
    rows.push(offerRow(item, offerItems.length, original));
    offerItems.push(item);
  }
  for (const item of result.items) {
    addOffer(item);
    for (const group of groups.filter((g) => g.medication.id === item.medication.id)) {
      group.offers.forEach((offer) => addOffer(offer, group.medication));
    }
  }
  const elsewhere = groups.filter((g) => !here.has(g.medication.id));
  const start = offerItems.length;
  elsewhere.forEach((g) => offerItems.push(...g.offers));
  render(
    box,
    html`<div class="rows">${rows}</div>
    <div id="offers-pager"></div>
    ${elsewhere.length ? alternativesHere(elsewhere, start) : ""}`,
  );
  renderPager($("#offers-pager"), { page, pageSize: PAGE_SIZE, total: result.total }, (next) => {
    page = next;
    loadOffers();
  });
  bindOrders(box, offerItems);
}

async function loadOffers() {
  const request = ++latestRequest;
  const box = $("#offers");
  if (!hasResults) render(box, loading("نحمّل أدوية الصيدلية…"));
  const q = $("#q").value.trim();
  try {
    const result = await pharmacies.offers(pharmacy.id, { q: q || undefined, category: category || undefined, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE });
    if (request !== latestRequest) return;
    hasResults = true;
    renderOffers(result);
  } catch (error) {
    if (request !== latestRequest) return;
    hasResults = false;
    render(box, html`<div class="card__body">${errorState(error, { retry: true })}</div>`);
    $("[data-action=retry]", box).addEventListener("click", loadOffers);
  }
}

export function mountPharmacyOffers(selectedPharmacy, canOrder) {
  pharmacy = selectedPharmacy;
  hasProfile = canOrder;
  const search = debounce(() => {
    category = "";
    page = 1;
    loadOffers();
  });
  $("#q").addEventListener("input", () => {
    latestRequest += 1;
    search();
  });
  loadOffers();
}
