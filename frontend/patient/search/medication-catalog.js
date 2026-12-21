import { medications } from "/api/shared/medications.js";
import { $, $$, debounce, html, render } from "../../shared/dom-helpers.js";
import { count } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { categoryBadge, renderCategoryChips } from "../../shared/medication-picker.js";
import { dosageForm } from "../../shared/arabic-labels.js";
import { badge, button, emptyState, errorState, loading } from "../../shared/ui-components.js";
import { showNearbyPharmacies } from "./nearby-pharmacies.js";

const BROWSE_LIMIT = 50;
const input = $("#q");
const suggestionBox = $("#suggestions");
let category = null;
let counts = {};
let activeSuggestion = -1;
let searchRequest = 0;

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

function renderCategoryFilters() {
  renderCategoryChips($("#chips"), { value: category, counts, label: "تصفّح بالتصنيف" }, (next) => {
    category = next;
    renderCategoryFilters();
    searchMedications();
  });
}

async function searchMedications() {
  const box = $("#results");
  const q = input.value.trim();
  const byName = q.length >= 2;
  const browsing = category !== null;
  const request = ++searchRequest;
  if (!byName && !browsing) {
    closeSuggestions();
    render(box, emptyState({ icon: "pill", title: "اكتب حرفين على الأقل، أو اختر تصنيفًا.", hint: "نبحث في الاسم التجاري والمادة الفعالة معًا، والتصنيف يعرض كل أدويته." }));
    return;
  }
  const target = byName ? suggestionBox : box;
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
    if (request === searchRequest) render(target, html`<div class="card__body">${errorState(error)}</div>`);
    return;
  }
  if (request !== searchRequest) return;
  renderResults(page, q, byName);
}

function renderResults(page, q, byName) {
  const box = byName ? suggestionBox : $("#results");
  const found = page.items;
  if (found.length === 0) {
    render(
      box,
      emptyState({
        icon: "search_x",
        title: byName ? "لا يوجد دواء بهذا الاسم في قائمة الأدوية" : "لا أدوية في هذا التصنيف",
        hint: byName && category ? "جرّب «الكل» بدل التصنيف المختار." : byName ? "ليس في قائمة الأدوية؟ اطلب من الإدارة إضافته." : undefined,
        action: byName && !category ? button("اطلب إضافته", { variant: "soft", href: `/patient/profile?type=NEW_MEDICATION&name=${encodeURIComponent(q)}#requests` }) : "",
      }),
    );
    return;
  }
  render(
    box,
    html`<div class="rows">
      ${page.total > found.length && !byName ? html`<p class="row small soft">يظهر أول ${found.length} من ${page.total}. اكتب اسم الدواء أو اختر تصنيفًا لتضييق القائمة.</p>` : ""}
      ${found.map((m, index) => html`<button type="button" class="row${byName ? " medication-search__option" : ""}" data-pick="${index}">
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
  if (byName) {
    suggestionBox.setAttribute("role", "listbox");
    suggestionBox.setAttribute("aria-label", "اقتراحات الأدوية");
    options.forEach((option, index) => {
      option.id = `medication-option-${index}`;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
    });
    input.setAttribute("aria-expanded", "true");
  }
  options.forEach((option, index) => {
    option.addEventListener("click", () => {
      closeSuggestions();
      showNearbyPharmacies(found[index]);
    });
  });
}

function handleSuggestionKey(event) {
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
}

async function loadCategories() {
  try {
    counts = Object.fromEntries((await medications.categories()).map((c) => [c.category, c.medications]));
  } catch {
    return;
  }
  renderCategoryFilters();
}

export function restoreMedicationCatalog() {
  $("#catalog").hidden = false;
  input.focus();
  searchMedications();
}

export function mountMedicationCatalog(initialQuery) {
  input.value = initialQuery;
  const searchAsYouType = debounce(searchMedications, 300);
  input.addEventListener("input", () => {
    searchRequest += 1;
    closeSuggestions();
    searchAsYouType();
  });
  input.addEventListener("keydown", handleSuggestionKey);
  document.addEventListener("pointerdown", (event) => {
    if (!$("#catalog").contains(event.target)) closeSuggestions();
  });
  loadCategories();
  searchMedications();
}
