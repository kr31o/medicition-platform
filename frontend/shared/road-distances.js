import { CONFIG } from "/api/shared/client.js";

const BASE = String(CONFIG.routing_url ?? "").trim().replace(/\/+$/, "");
export const ROUTING_ENABLED = BASE !== "";
const TIMEOUT_MS = 8000;
const TABLE_MAX = 60;
const cache = new Map();

const coord = ([lat, lng]) => `${Number(lng).toFixed(5)},${Number(lat).toFixed(5)}`;

async function fetchRoadData(path) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(`${BASE}${path}`, { signal: controller.signal });
    if (!response.ok) throw new Error(`routing ${response.status}`);
    const body = await response.json();
    if (body.code !== "Ok") throw new Error(`routing ${body.code}`);
    return body;
  } finally {
    clearTimeout(timer);
  }
}

function osrm(path) {
  if (!cache.has(path)) {
    const answer = fetchRoadData(path).catch(() => fetchRoadData(path));
    cache.set(path, answer);
    answer.catch(() => cache.delete(path));
  }
  return cache.get(path);
}

const usable = (point) => Array.isArray(point) && Number.isFinite(point[0]) && Number.isFinite(point[1]);

export async function roadRoute(from, to) {
  if (!ROUTING_ENABLED || !usable(from) || !usable(to)) return null;
  try {
    const body = await osrm(`/route/v1/driving/${coord(from)};${coord(to)}?overview=simplified&geometries=geojson&alternatives=3`);
    const best = body.routes.reduce((shortest, route) => (route.distance < shortest.distance ? route : shortest));
    return {
      km: best.distance / 1000,
      minutes: best.duration / 60,
      path: best.geometry.coordinates.map(([lng, lat]) => [lat, lng]),
      fastestKm: body.routes[0].distance / 1000,
    };
  } catch {
    return null;
  }
}

export async function roadDistances(from, pharmacies) {
  if (!ROUTING_ENABLED || !usable(from) || pharmacies.length === 0) return null;
  const destinations = pharmacies.map((p) => [Number(p.latitude), Number(p.longitude)]);
  try {
    const points = [from, ...destinations.slice(0, TABLE_MAX)].map(coord).join(";");
    const body = await osrm(`/table/v1/driving/${points}?sources=0&annotations=distance`);
    const sent = Math.min(destinations.length, TABLE_MAX);
    const meters = body.distances?.[0]?.slice(1);
    if (!Array.isArray(meters) || meters.length !== sent) return null;
    return destinations.map((_, index) => (typeof meters[index] === "number" ? meters[index] / 1000 : null));
  } catch {
    return null;
  }
}

export function withRoadDistances(pharmacies, distances) {
  if (!distances) return pharmacies.map((p) => ({ ...p, road_km: null, km: p.distance_km }));
  return pharmacies
    .map((p, index) => ({ ...p, road_km: distances[index] ?? null, km: distances[index] ?? p.distance_km }))
    .sort((a, b) => (a.km ?? Infinity) - (b.km ?? Infinity));
}
