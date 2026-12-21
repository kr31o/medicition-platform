import { ApiError } from "/api/shared/client.js";
import { pharmacies } from "/api/patient/pharmacies.js";
import { $, html, idFromPath, render } from "../../shared/dom-helpers.js";
import { formatDistance, formatMinutes } from "../../shared/display-formats.js";
import { startPage } from "../../shared/page-layout.js";
import { originLabel, pickOnMap, renderLocationBar, watchPatientLocation } from "../../shared/patient-location.js";
import { createMap } from "../../shared/map.js";
import { distanceKm } from "../../shared/syrian-cities.js";
import { ROUTING_ENABLED, roadRoute } from "../../shared/road-distances.js";
import { button, errorState, loading } from "../../shared/ui-components.js";
import { messagePharmacy } from "../../shared/conversations.js";
import { openPrescriptionDialog } from "./send-prescription-dialog.js";
import { mountPharmacyOffers } from "./pharmacy-offers.js";
import { checkOrderAccess } from "../profile/order-access.js";

await startPage("PATIENT");

const MAP_HINT = "اسمح للمتصفح بمعرفة موقعك، ثم اضغط «أعد المحاولة» في الأعلى.";
const id = idFromPath();

let pharmacy = null;
let position = null;
let map = null;
let where = { point: null };
let latestRoute = 0;
const orderAccess = checkOrderAccess();

async function renderDistance() {
  const request = ++latestRoute;
  const point = where.point;
  map.setMarkers([
    ...(point ? [{ position: point, kind: "center", label: "●", title: "موقعك" }] : []),
    { position, kind: "pharmacy", title: pharmacy.name },
  ]);
  if (!point) {
    $("#distance").hidden = true;
    render($("#distance"), "");
    map.setPath(null);
    map.setView(position);
    return;
  }
  const origin = originLabel(where);
  const show = (km, note) => {
    $("#distance").hidden = false;
    render(
      $("#distance"),
      html`<div class="distance">
        <span class="distance__value display">${formatDistance(km)}</span>
        <span class="distance__label">بينك وبين الصيدلية<span class="tiny muted">${note}</span></span>
      </div>`,
    );
  };
  const straight = distanceKm(point[0], point[1], position[0], position[1]);
  show(straight, ROUTING_ENABLED ? `خط مستقيم من ${origin}. نحسب مسافة الطريق…` : `خط مستقيم من ${origin}`);
  map.setPath([point, position], "straight");
  map.fit([point, position]);
  if (!ROUTING_ENABLED) return;
  const road = await roadRoute(point, position);
  if (request !== latestRoute) return;
  if (!road) {
    show(straight, `خط مستقيم من ${origin}. تعذّر حساب الطريق الآن`);
    return;
  }
  const fasterDiffers = formatDistance(road.fastestKm) !== formatDistance(road.km);
  show(road.km, `أقصر طريق بالسيارة من ${origin}، نحو ${formatMinutes(road.minutes)}${fasterDiffers ? `. الطريق الأسرع ${formatDistance(road.fastestKm)}` : ""}`);
  map.setPath(road.path, "route");
  map.fit(road.path);
}

function renderActions(hasProfile) {
  render(
    $("#actions"),
    html`${button("راسل الصيدلية", { variant: "outline", icon: "message_circle", action: "message", disabled: !hasProfile })}
      ${button("أرسل صورة وصفة", { variant: "primary", icon: "camera", action: "prescription", disabled: !hasProfile })}`,
  );
  $("[data-action=message]", $("#actions")).addEventListener("click", (event) => messagePharmacy(pharmacy.id, event.currentTarget));
  $("[data-action=prescription]", $("#actions")).addEventListener("click", () => openPrescriptionDialog({ pharmacy: { id: pharmacy.id, name: pharmacy.name } }));
}

function showPharmacy() {
  const p = pharmacy;
  document.title = `${p.name} · منصة الأدوية`;
  $("#name").textContent = p.name;
  $("#address").textContent = `${p.city}، ${p.address_line}`;
  $("#head").hidden = false;
  $("#content").hidden = false;
  position = [Number(p.latitude), Number(p.longitude)];
  render(
    $("#facts"),
    html`<div class="kv"><span class="kv__key">العنوان</span><bdi class="semi">${p.city}، ${p.address_line}</bdi></div>
      <div class="kv"><span class="kv__key">الهاتف</span><bdi dir="ltr" class="semi"><a href="tel:${p.phone}">${p.phone}</a></bdi></div>
      <div class="kv"><span class="kv__key">الإحداثيات</span><bdi dir="ltr" class="semi">${position[0].toFixed(6)}, ${position[1].toFixed(6)}</bdi></div>`,
  );
  $("#osm").href = `https://www.openstreetmap.org/?mlat=${position[0]}&mlon=${position[1]}#map=17/${position[0]}/${position[1]}`;
  map = createMap($("#map"), { center: position, zoom: 14, onPick: pickOnMap, noTilesHint: MAP_HINT });
  let drawn = false;
  watchPatientLocation((next) => {
    const moved = !drawn || String(next.point) !== String(where.point);
    drawn = true;
    where = next;
    renderLocationBar($("#whereami"), next);
    if (moved) renderDistance();
  });
}

async function loadPharmacyDetails() {
  render($("#state"), loading());
  try {
    pharmacy = await pharmacies.get(id);
  } catch (error) {
    const missing = error instanceof ApiError && error.status === 404;
    render($("#state"), html`<div class="section">${errorState(error, { retry: !missing })}</div>`);
    $("[data-action=retry]")?.addEventListener("click", loadPharmacyDetails);
    return;
  }
  render($("#state"), "");
  showPharmacy();
  const hasProfile = await orderAccess;
  renderActions(hasProfile);
  mountPharmacyOffers(pharmacy, hasProfile);
  if (hasProfile && new URLSearchParams(location.search).get("rx") === "1") {
    history.replaceState(null, "", location.pathname);
    openPrescriptionDialog({ pharmacy: { id: pharmacy.id, name: pharmacy.name } });
  }
}

await loadPharmacyDetails();
