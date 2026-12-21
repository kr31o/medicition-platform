import { $, $$ } from "../../shared/dom-helpers.js";
import { startPage } from "../../shared/page-layout.js";
import { wireSegmented } from "../../shared/ui-components.js";
import { mountMedicationCatalog, restoreMedicationCatalog } from "./medication-catalog.js";
import { mountNearbySearch, hideNearbyPharmacies } from "./nearby-pharmacies.js";
import { mountDirectory } from "./pharmacy-directory.js";

await startPage("PATIENT");

const params = new URLSearchParams(location.search);

function showTab(name) {
  $("#tab-medications").hidden = name !== "medications";
  $("#tab-pharmacies").hidden = name !== "pharmacies";
  $$("#search-tabs .segmented__item").forEach((item) => {
    item.classList.toggle("is-active", item.dataset.value === name);
    item.setAttribute("aria-pressed", String(item.dataset.value === name));
  });
  if (name === "pharmacies") mountDirectory();
  const url = new URL(location.href);
  if (name === "pharmacies") url.searchParams.set("tab", "pharmacies");
  else url.searchParams.delete("tab");
  history.replaceState(null, "", url);
}

wireSegmented($("#search-tabs"), showTab);

$("#change").addEventListener("click", () => {
  hideNearbyPharmacies();
  restoreMedicationCatalog();
});

mountNearbySearch();
mountMedicationCatalog(params.get("q") ?? "");
if (params.get("tab") === "pharmacies" || params.get("rx") === "1") showTab("pharmacies");
