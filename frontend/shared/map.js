import { CONFIG } from "/api/shared/client.js";

const L = window.L;
const TILES_URL = CONFIG.map_tiles_url || "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILES_ATTRIBUTION = CONFIG.map_tiles_attribution || '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';

const FIT_OPTIONS = { padding: [44, 44], maxZoom: 16 };
const PATH_STYLE = { color: "#7c5ce6", weight: 3, opacity: 0.9, dashArray: "4 9", lineCap: "round", interactive: false };
const ROUTE_STYLE = { color: "#7c5ce6", weight: 5, opacity: 0.85, lineCap: "round", lineJoin: "round", interactive: false };

function pinIcon(kind, label = "") {
  const dot = kind === "dot";
  const span = document.createElement("span");
  span.textContent = label;
  return L.divIcon({
    className: "",
    html: `<div class="map-pin map-pin--${kind}">${span.outerHTML}</div>`,
    iconSize: dot ? [24, 24] : [34, 34],
    iconAnchor: dot ? [12, 12] : [17, 34],
    popupAnchor: [0, dot ? -12 : -32],
  });
}

function popupNode(title, text) {
  const node = document.createElement("div");
  node.dir = "rtl";
  const strong = document.createElement("strong");
  strong.textContent = title;
  node.append(strong);
  if (text) node.append(document.createElement("br"), document.createTextNode(text));
  return node;
}

export function pharmacyMarkers(point, pharmacies, { firstRank = 1, describe }) {
  const markers = pharmacies.map((pharmacy, index) => ({
    position: [Number(pharmacy.latitude), Number(pharmacy.longitude)],
    kind: "pharmacy",
    label: String(firstRank + index),
    title: pharmacy.name,
    text: describe(pharmacy),
  }));
  if (point) markers.unshift({ position: point, kind: "center", label: "●", title: "موقعك" });
  return markers;
}

export function createMap(container, { center, zoom = 13, onPick, noTilesHint = "اختيار المدينة من القائمة يكفي." }) {
  container.classList.add("map-wrap");
  const box = document.createElement("div");
  box.className = "map";
  box.dir = "ltr";
  container.replaceChildren(box);

  const map = L.map(box, { center, zoom, scrollWheelZoom: true });
  const tiles = L.tileLayer(TILES_URL, { attribution: TILES_ATTRIBUTION }).addTo(map);
  const layer = L.layerGroup().addTo(map);
  let line = null;
  let bounds = null;
  let markers = [];
  let blank = false;
  let loaded = false;

  const notice = document.createElement("div");
  notice.className = "map__notice";
  notice.setAttribute("role", "status");
  notice.textContent = `تعذر تحميل صور الخريطة (لا إنترنت أو الخدمة محجوبة). يمكنك المتابعة بدونها: ${noTilesHint}`;

  const setBlank = (value) => {
    if (value === blank) return;
    blank = value;
    box.toggleAttribute("data-blank", value);
    if (value) container.append(notice);
    else notice.remove();
    drawMarkers();
  };
  tiles.on("tileload", () => {
    loaded = true;
    setBlank(false);
  });
  tiles.on("tileerror", () => {
    if (!loaded) setBlank(true);
  });
  map.on("click", (event) => {
    if (!blank) onPick?.(event.latlng.lat, event.latlng.lng);
  });

  new ResizeObserver(() => {
    map.invalidateSize();
    if (bounds) map.fitBounds(bounds, { ...FIT_OPTIONS, animate: false });
  }).observe(box);

  function drawMarkers() {
    layer.clearLayers();
    markers.forEach((marker) => {
      const movable = Boolean(marker.onMove) && !blank;
      const item = L.marker(marker.position, { icon: pinIcon(marker.kind ?? "pharmacy", marker.label), draggable: movable, autoPan: true });
      if (movable) {
        item.on("dragend", () => {
          const { lat, lng } = item.getLatLng();
          marker.onMove(lat, lng);
        });
      }
      if (marker.title) item.bindPopup(popupNode(marker.title, marker.text));
      item.addTo(layer);
    });
  }

  return {
    setView(point, focusZoom) {
      bounds = null;
      const current = map.getZoom();
      map.setView(point, focusZoom ? Math.max(current, focusZoom) : current);
    },
    setMarkers(next) {
      markers = next;
      drawMarkers();
    },
    setPath(points, kind = "straight") {
      line?.remove();
      line = points && points.length >= 2 ? L.polyline(points, kind === "route" ? ROUTE_STYLE : PATH_STYLE).addTo(map) : null;
    },
    fit(points) {
      const first = bounds === null;
      bounds = points && points.length >= 2 ? L.latLngBounds(points) : null;
      if (bounds) map.fitBounds(bounds, { ...FIT_OPTIONS, animate: !first });
    },
  };
}
