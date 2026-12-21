import { $, html, render } from "../../shared/dom-helpers.js";
import { createMap } from "../../shared/map.js";
import { DEFAULT_PLACE, distanceKm, findPlace, nearestPlace, parseLocation, PLACE_OPTIONS } from "../../shared/syrian-cities.js";
import { alertBox, setAlert, setBusy, showFieldErrors, toast } from "../../shared/ui-components.js";
import { hasOwnPoint, pointOf } from "./pharmacy-access.js";

const GPS_FAILED = "تعذر تحديد الموقع من هذا الجهاز. اضغط على الخريطة عند مكان صيدليتك، أو الصق إحداثياتها تحت الخريطة.";
const NO_TILES_HINT = "اضغط «موقعي الآن» وأنت داخل الصيدلية، أو الصق إحداثياتها في الحقل تحت الخريطة.";
const POINT_REQUIRED = "حدّد نقطة صيدليتك أولًا: اضغط على الخريطة عند مكانها بالضبط.";

export function setupLocation(form) {
  let pointError = false;
  let map = null;
  let shownCenter = "";

  render(
    $("#city"),
    html`<option value="">اختر المدينة أو المنطقة</option>
    ${PLACE_OPTIONS.map((group) => html`<optgroup label="${group.group}">${group.options.map((o) => html`<option value="${o.value}">${o.label}</option>`)}</optgroup>`)}`,
  );

  function drawPlace() {
    const place = findPlace(form.city);
    const point = pointOf(form);
    const own = hasOwnPoint(form);
    const offset = place && point ? distanceKm(point[0], point[1], place.lat, place.lng) : null;

    $("#city").value = place ? form.city : "";
    $("#city-hint").dataset.hint =
      !place && form.city ? `المسجل الآن: «${form.city}» (ليس في القائمة). اختر مدينة لتحديث المكان.` : "تنتقل الخريطة إليها لتحدد نقطتك";

    let tone;
    let message;
    if (pointError) [tone, message] = ["error", POINT_REQUIRED];
    else if (own) {
      tone = "success";
      message = html`حُدِّدت نقطة صيدليتك: <bdi dir="ltr" class="semi">${form.latitude}, ${form.longitude}</bdi>${
        offset !== null && offset <= 50 ? `، تبعد ${offset.toFixed(1)} كم عن مركز ${place.name}` : ""
      }. اسحب الدبوس إن أردت تصحيحها.`;
    } else if (point) {
      tone = "warning";
      message = `النقطة الآن على مركز ${place?.name ?? "المدينة"}، وليست مكان صيدليتك. اضغط على الخريطة عند صيدليتك بالضبط، أو اسحب الدبوس إليها.`;
    } else if (place) {
      tone = "warning";
      message = "لم تُحدَّد نقطة الصيدلية بعد. قرّب الخريطة واضغط عند مكان صيدليتك بالضبط، أو استعمل «موقعي الآن»، أو الصق إحداثياتها.";
    } else [tone, message] = ["note", "اختر المدينة أولًا، ثم اضغط على الخريطة عند مكان صيدليتك بالضبط."];
    render($("#point-status"), alertBox(tone, message));
    setAlert(
      $("#point-far"),
      "warning",
      offset !== null && offset > 50 ? `النقطة المحددة تبعد ${Math.round(offset)} كم عن ${place.name}. اختر المدينة من جديد أو صحّح النقطة، وإلا لن يجدك مرضى ${place.name}.` : "",
    );

    const focusZoom = point ? 16 : place ? 14 : undefined;
    const center = point ?? (place ? [place.lat, place.lng] : [DEFAULT_PLACE.lat, DEFAULT_PLACE.lng]);
    if (!map) map = createMap($("#map"), { center, zoom: focusZoom ?? 12, onPick: setPoint, noTilesHint: NO_TILES_HINT });
    else if (String(center) !== shownCenter) map.setView(center, focusZoom);
    shownCenter = String(center);
    map.setMarkers(point ? [{ position: point, kind: "pharmacy", onMove: setPoint }] : []);
  }

  function setPoint(lat, lng) {
    pointError = false;
    setPasteError(null);
    showFieldErrors($("#form"), {});
    setAlert($("#coordinates-error"), "error", "");
    const near = nearestPlace(lat, lng);
    if (!findPlace(form.city) && near.km <= 50) form.city = near.place.name;
    form.latitude = lat.toFixed(6);
    form.longitude = lng.toFixed(6);
    drawPlace();
  }

  $("#city").addEventListener("change", (event) => {
    const chosen = findPlace(event.target.value);
    if (!chosen) return;
    showFieldErrors($("#form"), {});
    const current = pointOf(form);
    const keep = current && hasOwnPoint(form) && distanceKm(current[0], current[1], chosen.lat, chosen.lng) <= 25;
    form.city = chosen.name;
    if (!keep) form.latitude = form.longitude = "";
    drawPlace();
  });

  $("#locate").addEventListener("click", (event) => {
    const locate = event.currentTarget;
    if (!navigator.geolocation) {
      toast.info(GPS_FAILED);
      return;
    }
    setBusy(locate, true);
    navigator.geolocation.getCurrentPosition(
      (position) => {
        setBusy(locate, false);
        setPoint(position.coords.latitude, position.coords.longitude);
        const accuracy = Math.round(position.coords.accuracy);
        if (accuracy > 150) toast.info(`دقة الجهاز الآن ضعيفة (نحو ${accuracy} م). اسحب الدبوس إلى مكان الصيدلية بالضبط.`);
      },
      () => {
        setBusy(locate, false);
        toast.info(GPS_FAILED);
      },
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
    );
  });

  const paste = $("#paste");
  const PASTE_NOTE = $("#paste-note").textContent;

  function setPasteError(message) {
    $("#paste-field").classList.toggle("has-error", Boolean(message));
    paste.toggleAttribute("aria-invalid", Boolean(message));
    const note = $("#paste-note");
    note.textContent = message ?? PASTE_NOTE;
    note.className = message ? "tiny paste-error" : "tiny muted";
    note.setAttribute("role", message ? "alert" : "note");
  }

  function usePasted() {
    const result = parseLocation(paste.value);
    if (result.error) {
      setPasteError(result.error);
      return;
    }
    setPoint(result.lat, result.lng);
    paste.value = "";
    $("#use-paste").disabled = true;
  }

  paste.addEventListener("input", () => {
    setPasteError(null);
    $("#use-paste").disabled = !paste.value.trim();
  });
  paste.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      usePasted();
    }
  });
  $("#use-paste").addEventListener("click", usePasted);

  function validate() {
    if (!form.city.trim()) {
      showFieldErrors($("#form"), { city: "اختر مدينة الصيدلية من القائمة." });
      toast.error("اختر مدينة الصيدلية من القائمة، ثم حدّد نقطتها على الخريطة.");
      return false;
    }
    if (!hasOwnPoint(form)) {
      pointError = true;
      drawPlace();
      toast.error(POINT_REQUIRED);
      return false;
    }
    return true;
  }

  return { drawPlace, validate };
}
