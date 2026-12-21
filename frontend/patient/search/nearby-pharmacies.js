import { pharmacies } from "/api/patient/pharmacies.js";
import { $, $$, html, render } from "../../shared/dom-helpers.js";
import { count, formatDistance, formatMoney } from "../../shared/display-formats.js";
import { openNowBadge } from "../../shared/pharmacy-hours.js";
import { icon } from "../../shared/icons.js";
import { pickOnMap, renderLocationBar, watchPatientLocation } from "../../shared/patient-location.js";
import { createMap, pharmacyMarkers } from "../../shared/map.js";
import { medicationLabel } from "../../shared/medication-picker.js";
import { SYRIA_VIEW } from "../../shared/syrian-cities.js";
import { ROUTING_ENABLED, roadDistances, withRoadDistances } from "../../shared/road-distances.js";
import { packUnit } from "../../shared/arabic-labels.js";
import { badge, button, emptyState, errorState, loading, stepper } from "../../shared/ui-components.js";
import { openOrderDialog } from "../orders/new-order-dialog.js";
import { checkOrderAccess } from "../profile/order-access.js";
import { renderAlternatives } from "./medication-alternatives.js";

let hasProfile = false;
let selected = null;
let quantity = 1;
let where = { point: null, status: "idle" };
let items = [];
let map = null;
let nearbyRequest = 0;

export function showNearbyPharmacies(medication) {
  selected = medication;
  render($("#alternatives"), "");
  $("#catalog").hidden = true;
  $("#nearby").hidden = false;
  $("#medication-name").textContent = medicationLabel(medication);
  $("#medication-meta").textContent = `${medication.generic_name} · العلبة ${count(medication.pack_size, medication.pack_unit)}${medication.manufacturer ? ` · ${medication.manufacturer}` : ""}`;
  if (!map) {
    map = createMap($("#map"), {
      center: where.point ?? SYRIA_VIEW.center,
      zoom: where.point ? 12 : SYRIA_VIEW.zoom,
      onPick: pickOnMap,
      noTilesHint: "اسمح للمتصفح بمعرفة موقعك، ثم اضغط «أعد المحاولة» في الأعلى.",
    });
  }
  renderMapNote();
  loadNearbyPharmacies();
}

export function hideNearbyPharmacies() {
  selected = null;
  nearbyRequest += 1;
  $("#nearby").hidden = true;
}

function renderMapNote() {
  if (!selected) return;
  $("#map-note").textContent = [
    where.point ? "اضغط على الخريطة إن أردت البحث حول مكان آخر." : "اضغط على الخريطة عند مكانك لنبحث حوله.",
    "يُستخدم موقعك لهذا البحث ويُحفظ مؤقتًا في هذا التبويب فقط.",
    ROUTING_ENABLED ? "مسافة الطريق من خدمة OSRM على خرائط OpenStreetMap." : "",
    `الوحدة: ${packUnit[selected.pack_unit]}.`,
  ]
    .filter(Boolean)
    .join(" ");
}

function renderMapMarkers() {
  map?.setMarkers(pharmacyMarkers(where.point, items, {
    describe: (p) => p.offer ? `${formatMoney(p.offer.unit_price, p.offer.currency)} للعلبة` : "",
  }));
}

function renderPharmacyOffers() {
  const box = $("#pharmacies");
  const nearest = items.findIndex((p) => p.open_now?.is_open);
  render(
    box,
    items.map(
      (p, index) => html`<div class="${index === nearest ? "card is-nearest" : "card"}">
        <button type="button" class="pharmacy-card__top" data-view="${index}">
          <span class="rank">${index + 1}</span>
          <span class="grow">
            <span class="pharmacy-card__name"><span class="strong">${p.name}</span>${index === nearest ? badge("primary", "الأقرب") : ""}</span>
            <span class="meta-line">${icon("map_pin", 15)} ${p.city}، ${p.address_line} — يبعد ${formatDistance(p.km)} ${p.road_km === null ? "بخط مستقيم" : "على الطريق"}</span>
            ${p.open_now ? html`<span class="meta-line">${openNowBadge(p)}</span>` : ""}
            <span class="meta-line">${icon("phone", 14)} <bdi dir="ltr">${p.phone}</bdi></span>
          </span>
          <span class="center">
            <span class="price block">${p.offer ? formatMoney(p.offer.unit_price, p.offer.currency) : "—"}</span>
            <span class="tiny muted">للعلبة</span>
          </span>
        </button>
        <div class="pharmacy-card__foot pharmacy-card__foot--actions">
          ${button(`اطلب ${count(quantity, "box")} من هنا`, { variant: "primary", disabled: !hasProfile, data: { order: index } })}
          ${button("صفحة الصيدلية", { variant: "soft", href: `/patient/pharmacies/${p.id}` })}
        </div>
      </div>`,
    ),
  );
  $$("[data-view]", box).forEach((el) =>
    el.addEventListener("click", () => {
      const p = items[Number(el.dataset.view)];
      map.setView([Number(p.latitude), Number(p.longitude)], 12);
    }),
  );
  $$("[data-order]", box).forEach((el) =>
    el.addEventListener("click", () => {
      const p = items[Number(el.dataset.order)];
      openOrderDialog({
        pharmacy: { id: p.id, name: p.name },
        initial: { medication: selected, quantity, unitPrice: p.offer?.unit_price, currency: p.offer?.currency },
      });
    }),
  );
}

function renderMissingMedication(alternativesAvailable) {
  const hint = alternativesAvailable
    ? "تتوفر بدائل بنفس التركيبة في صيدليات، تجدها في الأسفل مرتبة من الأقرب."
    : "جرّب كمية أقل أو أبلغ الإدارة أن الدواء غير متوفر.";
  const report = alternativesAvailable ? "" : button("أبلغ الإدارة أنه ناقص", { variant: "quiet", href: `/patient/profile?type=SHORTAGE&medication=${selected.id}#requests` });
  render(
    $("#pharmacies"),
    html`<div class="card">${emptyState({
      icon: "store",
      title: "لا توجد صيدليات يتوفر فيها هذا الدواء بهذه الكمية",
      hint,
      action: html`<div class="cluster" style="justify-content: center">${report}</div>`,
    })}</div>`,
  );
}

async function loadNearbyPharmacies() {
  if (!selected) return;
  const request = ++nearbyRequest;
  const box = $("#pharmacies");
  items = [];
  render($("#alternatives"), "");
  if (!where.point) {
    renderMapMarkers();
    render(
      box,
      where.status === "failed"
        ? html`<div class="card">${emptyState({ icon: "map_pinned", title: "حدّد موقعك لنبحث حولك", hint: "اضغط على الخريطة عند مكانك، فنعرض الصيدليات القريبة منه التي يتوفر فيها الدواء." })}</div>`
        : loading("نحدّد موقعك…"),
    );
    return;
  }
  const [lat, lng] = where.point;
  render(box, loading("نبحث في الصيدليات…"));
  const query = { lat, lng, medication_id: selected.id, quantity };
  const alternatives = pharmacies.nearbyAlternatives(query).catch(() => null);
  let nearby;
  try {
    nearby = (await pharmacies.nearby(query)).items;
  } catch (error) {
    if (request !== nearbyRequest) return;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", loadNearbyPharmacies);
    return;
  }
  if (request !== nearbyRequest) return;
  if (nearby.length === 0) {
    const others = await alternatives;
    if (request !== nearbyRequest) return;
    renderMapMarkers();
    renderMissingMedication(Boolean(others?.items.some((item) => item.pharmacies.length > 0)));
    renderAlternatives(others, showNearbyPharmacies);
    return;
  }
  items = withRoadDistances(nearby, null);
  renderPharmacyOffers();
  renderMapMarkers();
  alternatives.then((others) => {
    if (request === nearbyRequest) renderAlternatives(others, showNearbyPharmacies);
  });
  const roads = await roadDistances(where.point, nearby);
  if (request !== nearbyRequest || !roads) return;
  items = withRoadDistances(nearby, roads);
  renderPharmacyOffers();
  renderMapMarkers();
}

export function mountNearbySearch() {
  stepper($("#quantity"), {
    label: "عدد العلب",
    value: quantity,
    min: 1,
    max: 100,
    onChange: (n) => {
      quantity = n;
      loadNearbyPharmacies();
    },
  });
  watchPatientLocation((next) => {
    const moved = String(next.point) !== String(where.point);
    where = next;
    renderLocationBar($("#whereami"), next);
    renderMapNote();
    if (moved && next.point) map?.setView(next.point, 12);
    if (moved || (!next.point && next.status === "failed")) loadNearbyPharmacies();
  });
  checkOrderAccess().then((allowed) => {
    hasProfile = allowed;
    if (items.length) renderPharmacyOffers();
  });
}
