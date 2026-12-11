/**
 * البحث، بتبويبين [قرار المستخدم]: «دواء» (هنا) و«صيدلية» (directory.js، كانت صفحة مستقلة).
 *
 * البحث عن دواء: اكتب جزءًا من الاسم لتظهر اقتراحات توضح الاسم التجاري والمادة الفعالة والعيار
 * والشكل؛ اختر دواءً لعرض أقرب 50 صيدلية يتوفر فيها، مرتبة بالمسافة مع خريطة. بعدها يمكن اختيار
 * صيدلية للطلب أو اختيار بديل بنفس التركيبة.
 *
 * تُبحث الصيدليات كلها بلا حدّ للمسافة، وتُختار أقرب 50 بالخط المستقيم في الخادم، ثم تُرتَّب
 * بمسافة الطريق من خدمة OSRM الخارجية [خارجي] (shared/routing.js). إن لم ترد الخدمة تبقى
 * مسافة الخط المستقيم ويُكتب ذلك.
 *
 * مركز البحث هو موقع المريض: يحدده المتصفح تلقائيًا عند فتح الصفحة، وإن فشل يضغط
 * المريض على الخريطة عند مكانه (shared/location.js).
 */

import { medications, patients, pharmacies } from "../shared/api.js";
import { $, $$, debounce, html, render } from "../shared/dom.js";
import { count, formatDistance, formatMoney } from "../shared/format.js";
import { openNowBadge } from "../shared/hours.js";
import { icon } from "../shared/icons.js";
import { startPage } from "../shared/layout.js";
import { pickOnMap, renderLocationBar, watchPatientLocation } from "../shared/location.js";
import { createMap } from "../shared/map.js";
import { categoryBadge, medicationLabel, renderCategoryChips } from "../shared/medication.js";
import { SYRIA_VIEW } from "../shared/places.js";
import { ROUTING_ENABLED, roadDistances, withRoadDistances } from "../shared/routing.js";
import { dosageForm, packUnit } from "../shared/text.js";
import { alertBox, badge, button, emptyState, errorState, loading, stepper, wireSegmented } from "../shared/ui.js";
import { mountDirectory } from "./directory.js";
import { openOrderDialog } from "./order-dialog.js";

await startPage("PATIENT");

// ----------------------------------------------------------------------------- التبويبان

const params = new URLSearchParams(location.search);

function showTab(name) {
  $("#tab-medications").hidden = name !== "medications";
  $("#tab-pharmacies").hidden = name !== "pharmacies";
  $$("#search-tabs .segmented__item").forEach((item) => {
    item.classList.toggle("is-active", item.dataset.value === name);
    item.setAttribute("aria-pressed", String(item.dataset.value === name));
  });
  if (name === "pharmacies") mountDirectory();
  // الرابط يحفظ التبويب: الرجوع إلى الصفحة يعيد المريض إليه.
  const url = new URL(location.href);
  if (name === "pharmacies") url.searchParams.set("tab", "pharmacies");
  else url.searchParams.delete("tab");
  history.replaceState(null, "", url);
}

wireSegmented($("#search-tabs"), showTab);

// كم دواءً يُعرض عند تصفّح تصنيف بلا كتابة اسم.
const BROWSE_LIMIT = 50;

let hasProfile = false;
// null: لم يختر المريض تصنيفًا بعد. "": اختار «الكل». غير ذلك: تصنيف بعينه.
let category = null;
let counts = {};
let found = [];
let lastPage = null;
let selected = null;
let quantity = 1;
let where = { point: null, status: "idle" };
let items = [];
let map = null;
// يزيد مع كل طلب: جواب طلب قديم لا يكتب فوق نتيجة أحدث منه.
let searchAsk = 0;
let nearbyAsk = 0;

// ----------------------------------------------------------------------------- 1. الكتالوج

const input = $("#q");
const suggestionBox = $("#suggestions");
let suggestionsMode = false;
let activeSuggestion = -1;
// ?q= يأتي من صفحة صيدلية لا تعرض الدواء: «ابحث عنه في صيدليات أخرى».
input.value = new URLSearchParams(location.search).get("q") ?? "";

function closeSuggestions() {
  suggestionBox.hidden = true;
  suggestionBox.removeAttribute("role");
  suggestionBox.removeAttribute("aria-label");
  input.setAttribute("aria-expanded", "false");
  input.removeAttribute("aria-activedescendant");
  activeSuggestion = -1;
}

function setActiveSuggestion(index) {
  const options = $$("[data-pick]", suggestionBox);
  if (!options.length) return;
  activeSuggestion = (index + options.length) % options.length;
  options.forEach((option, optionIndex) => {
    const active = optionIndex === activeSuggestion;
    option.setAttribute("aria-selected", String(active));
    option.classList.toggle("is-active", active);
  });
  const option = options[activeSuggestion];
  input.setAttribute("aria-activedescendant", option.id);
  option.scrollIntoView({ block: "nearest" });
}

function drawChips() {
  renderCategoryChips($("#chips"), { value: category, counts, label: "تصفّح بالتصنيف" }, (next) => {
    category = next;
    drawChips();
    loadResults();
  });
}

async function loadResults() {
  const box = $("#results");
  const q = input.value.trim();
  // بالاسم (حرفان على الأقل)، أو بتصفّح تصنيف (أو «الكل»)، أو بهما معًا.
  const byName = q.length >= 2;
  const browsing = category !== null;
  const mine = ++searchAsk;
  if (!byName && !browsing) {
    suggestionsMode = false;
    closeSuggestions();
    render(box, emptyState({ icon: "pill", title: "اكتب حرفين على الأقل، أو اختر تصنيفًا.", hint: "نبحث في الاسم التجاري والمادة الفعالة معًا، والتصنيف يعرض كل أدويته." }));
    return;
  }
  const target = byName ? suggestionBox : box;
  suggestionsMode = byName;
  activeSuggestion = -1;
  input.removeAttribute("aria-activedescendant");
  if (byName) {
    box.replaceChildren();
    suggestionBox.hidden = false;
    suggestionBox.removeAttribute("role");
    suggestionBox.removeAttribute("aria-label");
    input.setAttribute("aria-expanded", "true");
  } else {
    closeSuggestions();
  }
  render(target, loading("جارٍ البحث…"));
  let page;
  try {
    page = await medications.search({
      q: byName ? q : undefined,
      category: category || undefined,
      limit: browsing ? BROWSE_LIMIT : 12,
    });
  } catch (error) {
    if (mine === searchAsk) render(target, html`<div class="card__body">${errorState(error)}</div>`);
    return;
  }
  if (mine !== searchAsk) return;
  lastPage = page;
  drawResults();
}

function drawResults() {
  const box = suggestionsMode ? suggestionBox : $("#results");
  if (suggestionsMode) {
    activeSuggestion = -1;
    input.removeAttribute("aria-activedescendant");
  }
  const page = lastPage;
  const q = input.value.trim();
  const byName = q.length >= 2;
  found = page.items;
  if (found.length === 0) {
    render(
      box,
      emptyState({
        icon: "search_x",
        title: byName ? "لا يوجد دواء بهذا الاسم في قائمة الأدوية" : "لا أدوية في هذا التصنيف",
        hint: byName && category ? "جرّب «الكل» بدل التصنيف المختار." : byName ? "ليس في قائمة الأدوية؟ اطلب من الإدارة إضافته." : undefined,
        // [قرار المستخدم] دواء غير موجود في القائمة: طلب للإدارة باسمه.
        action: byName && !category ? button("اطلب إضافته", { variant: "soft", href: `/patient/profile?type=NEW_MEDICATION&name=${encodeURIComponent(q)}#requests` }) : "",
      }),
    );
    if (suggestionsMode) {
      suggestionBox.removeAttribute("role");
      suggestionBox.removeAttribute("aria-label");
      input.setAttribute("aria-expanded", "true");
    }
    return;
  }
  render(
    box,
    html`<div class="rows">
      ${page.total > found.length && !suggestionsMode ? html`<p class="row small soft">يظهر أول ${found.length} من ${page.total}. اكتب اسم الدواء أو اختر تصنيفًا لتضييق القائمة.</p>` : ""}
      ${found.map((m, index) => html`<button type="button" class="row${suggestionsMode ? " medication-search__option" : ""}" data-pick="${index}">
          <span class="result">
            <span class="tile">${icon("pill", 20)}</span>
            <span>
              <span class="cluster cluster--tight medication-search__title">
                <span class="semi"><bdi>${m.brand_name}</bdi></span>
                ${badge("primary", m.strength)}
                ${badge("neutral", dosageForm[m.dosage_form] ?? m.dosage_form)}
              </span>
              <span class="small muted block">المادة الفعالة: ${m.generic_name} · العلبة ${count(m.pack_size, m.pack_unit)}${m.manufacturer ? ` · ${m.manufacturer}` : ""}</span>
            </span>
          </span>
          <span class="cluster" style="--gap: 10px"><span class="result__category">${categoryBadge(m.category)}</span><span class="muted">${icon("chevron_left", 20)}</span></span>
        </button>`)}
    </div>`,
  );
  const options = $$("[data-pick]", box);
  if (suggestionsMode) {
    suggestionBox.setAttribute("role", "listbox");
    suggestionBox.setAttribute("aria-label", "اقتراحات الأدوية");
    options.forEach((option, index) => {
      option.id = `medication-option-${index}`;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
    });
    input.setAttribute("aria-expanded", "true");
  }
  options.forEach((el) => el.addEventListener("click", () => choose(found[Number(el.dataset.pick)])));
}

const searchAsYouType = debounce(loadResults, 300);
input.addEventListener("input", () => {
  searchAsk += 1;
  closeSuggestions();
  searchAsYouType();
});
input.addEventListener("keydown", (event) => {
  if (suggestionBox.hidden) return;
  const options = $$("[data-pick]", suggestionBox);
  if (event.key === "ArrowDown" && options.length) {
    event.preventDefault();
    setActiveSuggestion(activeSuggestion + 1);
  } else if (event.key === "ArrowUp" && options.length) {
    event.preventDefault();
    setActiveSuggestion(activeSuggestion < 0 ? options.length - 1 : activeSuggestion - 1);
  } else if (event.key === "Enter" && activeSuggestion >= 0) {
    event.preventDefault();
    options[activeSuggestion]?.click();
  } else if (event.key === "Escape") {
    closeSuggestions();
  }
});
document.addEventListener("pointerdown", (event) => {
  if (!$("#catalog").contains(event.target)) closeSuggestions();
});

// ----------------------------------------------------------------------------- 2. الصيدليات القريبة

function choose(medication) {
  closeSuggestions();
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
  drawNote();
  loadNearby();
}

$("#change").addEventListener("click", () => {
  selected = null;
  nearbyAsk += 1;
  $("#nearby").hidden = true;
  $("#catalog").hidden = false;
  input.focus();
  loadResults();
});

function drawNote() {
  if (!selected) return;
  $("#map-note").textContent = [
    where.point ? "اضغط على الخريطة إن أردت البحث حول مكان آخر." : "اضغط على الخريطة عند مكانك لنبحث حوله.",
    "موقعك يُستخدم لهذا البحث فقط ولا يُحفظ في الخادم.",
    ROUTING_ENABLED ? "مسافة الطريق من خدمة OSRM على خرائط OpenStreetMap." : "",
    `الوحدة: ${packUnit[selected.pack_unit]}.`,
  ]
    .filter(Boolean)
    .join(" ");
}

/** دبوس بنفسجي لموقع المريض، ودبوس أخضر مرقّم لكل صيدلية بنفس ترتيب القائمة. */
function drawMarkers() {
  map?.setMarkers([
    ...(where.point ? [{ position: where.point, kind: "center", label: "●", title: "موقعك" }] : []),
    ...items.map((p, index) => ({
      position: [Number(p.latitude), Number(p.longitude)],
      kind: "pharmacy",
      label: String(index + 1),
      title: p.name,
      text: p.offer ? `${formatMoney(p.offer.unit_price, p.offer.currency)} للعلبة` : "",
    })),
  ]);
}

function drawItems() {
  const box = $("#pharmacies");
  // [قرار المستخدم] «الأقرب»: أول صيدلية مفتوحة الآن في القائمة المرتبة بالمسافة.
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
  // الضغط على البطاقة يحرك الخريطة إلى الصيدلية دون تغيير مركز البحث.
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

/** لا نتائج في أي صيدلية: يعرض البدائل إن توفرت، وإلا يتيح إبلاغ الإدارة. */
function drawNothing(alternativesAvailable) {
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

// ----------------------------------------------------------------------------- البدائل

/** سطر التوفر لبديل: أقرب الصيدليات (حتى 3) بمسافتها وسعرها، أو أنه غير متوفر. */
function availabilityLine(item) {
  if (item.pharmacies.length === 0) {
    return html`<span class="small muted block">غير متوفر بهذه الكمية في أي صيدلية الآن</span>`;
  }
  const near = item.pharmacies.map((p) => `${p.name} (${formatDistance(p.distance_km)}، ${formatMoney(p.offer.unit_price, p.offer.currency)})`).join("، ");
  const more = item.pharmacies_total - item.pharmacies.length;
  return html`<span class="small block">${icon("store", 14)} أقرب الصيدليات المتوفر فيها: ${near}${more > 0 ? `، و${count(more, "pharmacy")} غيرها` : ""}</span>`;
}

function drawAlternatives(result) {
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
      choose(result.items[Number(el.dataset.alternative)].medication);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }),
  );
}

async function loadNearby() {
  if (!selected) return;
  const mine = ++nearbyAsk;
  const box = $("#pharmacies");
  items = [];
  render($("#alternatives"), "");
  if (!where.point) {
    drawMarkers();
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
  // البدائل بالتوازي مع الصيدليات. إن تعذّرت لا تظهر، والبحث نفسه يبقى صحيحًا.
  const alternatives = pharmacies.nearbyAlternatives({ lat, lng, medication_id: selected.id, quantity }).catch(() => null);
  let nearby;
  try {
    nearby = (await pharmacies.nearby({ lat, lng, medication_id: selected.id, quantity })).items;
  } catch (error) {
    if (mine !== nearbyAsk) return;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", loadNearby);
    return;
  }
  if (mine !== nearbyAsk) return;
  if (nearby.length === 0) {
    const others = await alternatives;
    if (mine !== nearbyAsk) return;
    drawMarkers();
    drawNothing(Boolean(others?.items.some((item) => item.pharmacies.length > 0)));
    drawAlternatives(others);
    return;
  }
  items = withRoadDistances(nearby, null);
  drawItems();
  drawMarkers();
  alternatives.then((others) => {
    if (mine === nearbyAsk) drawAlternatives(others);
  });
  // مسافة الطريق لكل صيدلية بطلب واحد؛ تُرتَّب بها حين تصل.
  const roads = await roadDistances(where.point, nearby);
  if (mine !== nearbyAsk || !roads) return;
  items = withRoadDistances(nearby, roads);
  drawItems();
  drawMarkers();
}

stepper($("#quantity"), {
  label: "عدد العلب",
  value: quantity,
  min: 1,
  max: 100,
  onChange: (n) => {
    quantity = n;
    loadNearby();
  },
});
watchPatientLocation((next) => {
  const moved = String(next.point) !== String(where.point);
  where = next;
  renderLocationBar($("#whereami"), next);
  drawNote();
  // موقع جديد (من المتصفح أو من الخريطة) يعيد الخريطة إليه ويعيد البحث حوله.
  if (moved && next.point) map?.setView(next.point, 12);
  if (moved || (!next.point && next.status === "failed")) loadNearby();
});

// ----------------------------------------------------------------------------- البداية

async function loadProfile() {
  try {
    hasProfile = Boolean(await patients.me());
  } catch {
    return;
  }
  const box = $("#profile-alert");
  box.hidden = hasProfile;
  if (!hasProfile) {
    render(box, alertBox("warning", "أكمل ملفك الشخصي قبل إرسال أي طلب.", { action: button("إكمال الملف", { size: "sm", href: "/patient/profile" }) }));
  }
  if (items.length) drawItems();
}

async function loadCategories() {
  try {
    counts = Object.fromEntries((await medications.categories()).map((c) => [c.category, c.medications]));
  } catch {
    return;
  }
  drawChips();
}

loadProfile();
loadCategories();
loadResults();
if (params.get("tab") === "pharmacies" || params.get("rx") === "1") showTab("pharmacies");
