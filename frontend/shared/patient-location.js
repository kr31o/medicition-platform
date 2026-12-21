import { formatDistance } from "./display-formats.js";
import { html, render } from "./dom-helpers.js";
import { inSyria, nearestPlace } from "./syrian-cities.js";
import { button } from "./ui-components.js";

const KEY = "medplat.location";
const IDLE = { status: "idle", point: null, source: null, accuracy: null, problem: null };
const COARSE_M = 1000;
const NEAR_KM = 40;

function readSavedLocation() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(KEY) ?? "null");
    if (saved && (saved.status === "ready" || saved.status === "failed")) return { ...IDLE, ...saved };
  } catch {
  }
  return IDLE;
}

let state = readSavedLocation();
let generation = 0;
const listeners = new Set();

function updateLocation(next) {
  state = next;
  try {
    if (next.status === "ready" || next.status === "failed") sessionStorage.setItem(KEY, JSON.stringify(next));
    else if (next.status === "idle") sessionStorage.removeItem(KEY);
  } catch {
  }
  listeners.forEach((listener) => listener(location()));
}

const round = (degrees) => Math.round(degrees * 1e6) / 1e6;

function fail(problem) {
  updateLocation(state.point ? { ...state, status: "ready", problem } : { ...IDLE, status: "failed", problem });
}

function locate({ fresh = false } = {}) {
  if (state.status === "locating") return;
  if (!("geolocation" in navigator)) return fail("unsupported");
  if (window.isSecureContext === false) return fail("insecure");
  const asked = ++generation;
  updateLocation({ ...state, status: "locating", problem: null });
  navigator.geolocation.getCurrentPosition(
    (position) => {
      if (asked !== generation) return;
      const { latitude, longitude, accuracy } = position.coords;
      if (!inSyria(latitude, longitude)) return fail("outside");
      updateLocation({ status: "ready", point: [round(latitude), round(longitude)], source: "gps", accuracy: Number.isFinite(accuracy) ? accuracy : null, problem: null });
    },
    (error) => {
      if (asked !== generation) return;
      fail(error.code === 1 ? "denied" : error.code === 3 ? "timeout" : "unavailable");
    },
    { enableHighAccuracy: true, timeout: 15000, maximumAge: fresh ? 0 : 60000 },
  );
}

export function pickOnMap(lat, lng) {
  generation += 1;
  updateLocation({ status: "ready", point: [round(lat), round(lng)], source: "map", accuracy: null, problem: null });
}

function location() {
  let near = null;
  if (state.point) {
    const nearest = nearestPlace(state.point[0], state.point[1]);
    near = nearest.km <= NEAR_KM ? nearest.place.name : null;
  }
  return { ...state, near };
}

export function watchPatientLocation(onChange) {
  listeners.add(onChange);
  onChange(location());
  if (state.status === "idle") locate();
}

const PROBLEMS = {
  denied: "المتصفح ممنوع من معرفة موقعك",
  unavailable: "خدمة تحديد الموقع في هذا الجهاز لا ترد الآن",
  timeout: "تأخر تحديد الموقع كثيرًا",
  unsupported: "هذا المتصفح لا يدعم تحديد الموقع",
  insecure: "تحديد الموقع تلقائيًا غير متاح عبر هذا الاتصال",
  outside: "الموقع الذي حدّده المتصفح خارج سوريا",
};
const NO_RETRY = new Set(["unsupported", "insecure"]);

export const originLabel = (where) => (where.source === "gps" ? "موقعك الحالي" : "النقطة التي حدّدتها");

export function renderLocationBar(container, where) {
  const { status, source, accuracy, problem, near } = where;
  const place = near ? `قرب ${near}` : null;
  const coarse = source === "gps" && accuracy !== null && accuracy > COARSE_M;
  const precision = accuracy !== null ? `بدقة نحو ${formatDistance(accuracy / 1000)}` : null;
  const facts = [place, precision].filter(Boolean).join("، ");

  let tone = "ok";
  let title;
  let detail;
  if (status === "failed") {
    tone = "none";
    title = "لم نستطع تحديد موقعك تلقائيًا";
    detail = `${PROBLEMS[problem]}. ${problem === "denied" ? "اسمح له من أيقونة القفل بجانب عنوان الصفحة، أو اضغط" : "اضغط"} على الخريطة عند مكانك.`;
  } else if (status !== "ready") {
    tone = "busy";
    title = "نحدّد موقعك…";
    detail = "إن سألك المتصفح، اسمح له بمعرفة موقعك.";
  } else if (problem) {
    tone = "approx";
    title = "لم يتغيّر موقعك";
    detail = `${PROBLEMS[problem]}. المسافات ما زالت تُحسب من ${source === "gps" ? "موقعك السابق" : "النقطة التي حدّدتها على الخريطة"}.`;
  } else if (source === "gps") {
    tone = coarse ? "approx" : "ok";
    title = coarse ? "موقعك تقريبي" : "حدّدنا موقعك";
    detail = coarse ? `${facts} فقط. اضغط على الخريطة عند مكانك بالضبط لتصحيحه.` : facts ? `${facts}. المسافات تُحسب منه.` : "المسافات تُحسب منه.";
  } else {
    title = "موقعك هو النقطة التي حدّدتها على الخريطة";
    detail = `${place ? `${place}. ` : ""}اضغط على الخريطة لتغييرها.`;
  }
  const busy = status === "locating" || status === "idle";
  const canRetry = !busy && !NO_RETRY.has(problem);
  const label = status === "failed" ? "أعد المحاولة" : source === "gps" ? "تحديث" : "حدّد تلقائيًا";

  render(
    container,
    html`<div class="whereami whereami--${tone}" role="status" aria-live="polite">
      <span class="whereami__pin" aria-hidden="true"></span>
      <div class="whereami__text"><span class="whereami__title">${title}</span><span class="whereami__detail">${detail}</span></div>
      ${canRetry ? button(label, { size: "sm", variant: "soft", icon: status === "failed" ? "rotate_cw" : "locate_fixed", action: "relocate" }) : ""}
    </div>`,
  );
  container.querySelector("[data-action=relocate]")?.addEventListener("click", () => locate({ fresh: true }));
}
