import { pharmacies } from "/api/patient/pharmacies.js";
import { $, debounce, html, render } from "../../shared/dom-helpers.js";
import { count, formatDistance } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { originLabel, pickOnMap, renderLocationBar, watchPatientLocation } from "../../shared/patient-location.js";
import { createMap, pharmacyMarkers } from "../../shared/map.js";
import { SYRIA_VIEW } from "../../shared/syrian-cities.js";
import { ROUTING_ENABLED, roadDistances, withRoadDistances } from "../../shared/road-distances.js";
import { openNowBadge } from "../../shared/pharmacy-hours.js";
import { emptyState, errorState, loading, renderPager } from "../../shared/ui-components.js";

const RX = new URLSearchParams(location.search).get("rx") === "1";
const PAGE_SIZE = 20;
const MAP_HINT = "اسمح للمتصفح بمعرفة موقعك، ثم اضغط «أعد المحاولة» في الأعلى.";

let where = { point: null };
let page = 1;
let requestNumber = 0;
let shown = false;
let map = null;

function orderNote(items, roads) {
  if (items[0].km === null) return "مرتبة بالاسم. تظهر المسافات بعد تحديد موقعك.";
  const origin = originLabel(where);
  if (Array.isArray(roads)) {
    return items.every((p) => p.road_km !== null)
      ? `مرتبة من الأقرب إلى ${origin} بمسافة الطريق.`
      : `مرتبة من الأقرب إلى ${origin} بمسافة الطريق، وبالخط المستقيم حيث لم يُحسب طريق.`;
  }
  if (!ROUTING_ENABLED) return `مرتبة من الأقرب إلى ${origin} بالخط المستقيم.`;
  if (roads === null) return `مرتبة من الأقرب إلى ${origin} بالخط المستقيم: تعذّر حساب مسافات الطريق الآن.`;
  return `مرتبة من الأقرب إلى ${origin}. نحسب مسافات الطريق…`;
}

function renderPharmacyDirectory(result, roads) {
  const items = withRoadDistances(result.items, roads);
  const firstRank = (page - 1) * PAGE_SIZE + 1;
  const q = $("#dir-q").value.trim();
  const box = $("#dir-list");
  if (items.length === 0) {
    render(
      box,
      html`<div class="card">${emptyState({
        icon: "store",
        title: q ? `لا صيدلية معتمدة تطابق «${q}»` : "لا صيدليات معتمدة في المنصة بعد",
        hint: q ? "جرّب اسمًا آخر أو اسم المدينة." : "تظهر الصيدلية هنا بعد أن يعتمدها مدير النظام.",
      })}</div>`,
    );
  } else {
    render(
      box,
      html`<p class="small soft" aria-live="polite">${count(result.total, "pharmacy")}، ${orderNote(items, roads)}</p>
      ${items.map(
        (p, index) => html`<a class="card card--link" href="/patient/pharmacies/${p.id}${RX ? "?rx=1" : ""}">
          <div class="pharmacy-line">
            <span class="rank">${firstRank + index}</span>
            <span class="grow">
              <span class="strong block">${p.name}</span>
              <span class="meta-line">${icon("map_pin", 15)} ${p.city}، ${p.address_line}</span>
              ${p.open_now ? html`<span class="meta-line">${openNowBadge(p)}</span>` : ""}
              <span class="meta-line">${icon("phone", 14)} <bdi dir="ltr">${p.phone}</bdi></span>
            </span>
            ${p.km === null
              ? ""
              : html`<span class="distance distance--sm"><span class="distance__value">${formatDistance(p.km)}</span><span class="tiny muted">${p.road_km === null ? "خط مستقيم" : "على الطريق"}</span></span>`}
          </div>
        </a>`,
      )}
      <div id="dir-pager"></div>`,
    );
    renderPager($("#dir-pager"), { page, pageSize: PAGE_SIZE, total: result.total, bare: true }, (next) => {
      page = next;
      loadPharmacyDirectory();
    });
  }

  const markers = pharmacyMarkers(where.point, items, {
    firstRank,
    describe: (p) => p.km === null ? p.city : `${p.city} — ${formatDistance(p.km)}`,
  });
  map.setMarkers(markers);
  if (markers.length >= 2) map.fit(markers.map((m) => m.position));
  else map.setView(markers[0]?.position ?? SYRIA_VIEW.center, markers.length ? 12 : undefined);
}

async function loadPharmacyDirectory() {
  const currentRequestNumber = ++requestNumber;
  const box = $("#dir-list");
  if (!shown) render(box, loading("نحمّل الصيدليات…"));
  const q = $("#dir-q").value.trim();
  let result;
  try {
    result = await pharmacies.directory({ lat: where.point?.[0], lng: where.point?.[1], q: q || undefined, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE });
  } catch (error) {
    if (currentRequestNumber !== requestNumber) return;
    shown = false;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", loadPharmacyDirectory);
    return;
  }
  if (currentRequestNumber !== requestNumber) return;
  shown = true;
  renderPharmacyDirectory(result, ROUTING_ENABLED && where.point ? undefined : null);
  if (!where.point || !ROUTING_ENABLED) return;
  const roads = await roadDistances(where.point, result.items);
  if (currentRequestNumber === requestNumber) renderPharmacyDirectory(result, roads);
}

export function mountDirectory() {
  if (map) return;
  if (RX) $("#sub").textContent = "اختر الصيدلية التي تريد إرسال صورة الوصفة إليها، والأقرب إليك أولًا";
  map = createMap($("#dir-map"), { center: SYRIA_VIEW.center, zoom: SYRIA_VIEW.zoom, onPick: pickOnMap, noTilesHint: MAP_HINT });
  $("#dir-q").addEventListener(
    "input",
    debounce(() => {
      page = 1;
      loadPharmacyDirectory();
    }, 300),
  );
  watchPatientLocation((next) => {
    const moved = String(next.point) !== String(where.point);
    where = next;
    renderLocationBar($("#dir-whereami"), next);
    $("#dir-map-note").textContent = [
      next.point ? "اضغط على الخريطة إن أردت تغيير موقعك." : "اضغط على الخريطة عند مكانك لتُحسب المسافات منه.",
      "يُستخدم موقعك لحساب المسافة ويُحفظ مؤقتًا في هذا التبويب فقط.",
      ROUTING_ENABLED ? "مسافة الطريق من خدمة OSRM على خرائط OpenStreetMap." : "",
    ]
      .filter(Boolean)
      .join(" ");
    if (moved) {
      page = 1;
      loadPharmacyDirectory();
    }
  });
  if (!shown && requestNumber === 0) loadPharmacyDirectory();
}
