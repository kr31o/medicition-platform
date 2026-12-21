import { pharmacies } from "/api/pharmacy/profile.js";
import { $, html, render } from "../../shared/dom-helpers.js";
import { hoursChanged, hoursFields, openNowBadge, readHours, wireHours } from "../../shared/pharmacy-hours.js";
import { startPage } from "../../shared/page-layout.js";
import { pharmacyStatusBadge, statusTimeline } from "../../shared/order-components.js";
import { fieldErrors } from "../../shared/arabic-labels.js";
import {
  alertBox, button, errorState, loading, setAlert, setBusy, showFieldErrors, toast,
} from "../../shared/ui-components.js";
import { setupLocation } from "./location.js";
import { setupDocuments } from "./documents.js";
import { setupPharmacists } from "./pharmacists.js";

await startPage("PHARMACY");

const FIELDS = ["name", "phone", "city", "address_line", "latitude", "longitude"];
let pharmacy = null;
const form = Object.fromEntries(FIELDS.map((key) => [key, ""]));
const locationPicker = setupLocation(form);

function renderProfileHeader() {
  render(
    $("#head"),
    html`<header class="page-head">
      <div>
        <h1>${pharmacy ? pharmacy.name : "إنشاء ملف الصيدلية"}</h1>
        ${pharmacy ? "" : html`<div class="page-head__sub">بعد إنشاء الملف ورفع الرخصة يراجع مدير النظام الطلب، ثم تظهر صيدليتك للمرضى.</div>`}
      </div>
      ${pharmacy ? html`<div class="page-head__actions">${openNowBadge(pharmacy)}${pharmacyStatusBadge(pharmacy.status)}</div>` : ""}
    </header>`,
  );
  const box = $("#status-alerts");
  const status = pharmacy?.status;
  box.hidden = !pharmacy || status === "ACTIVE";
  render(
    box,
    status === "PENDING_APPROVAL"
      ? alertBox("info", "طلبك قيد المراجعة. تأكد من رفع رخصة الصيدلية. ستصلك رسالة عند اعتمادها.")
      : status === "REJECTED"
        ? alertBox("error", `لم يُعتمد الطلب: ${pharmacy.status_reason}. عدّل ما يلزم ثم أعد التقديم.`, { action: button("إعادة التقديم", { size: "sm", action: "resubmit" }) })
        : status === "SUSPENDED"
          ? alertBox("warning", `صيدليتك موقوفة: ${pharmacy.status_reason}. لا تظهر للمرضى حتى يُعاد تفعيلها.`)
          : "",
  );
  $("[data-action=resubmit]", box)?.addEventListener("click", async (event) => {
    const submit = event.currentTarget;
    setBusy(submit, true);
    try {
      pharmacy = await pharmacies.resubmit();
      toast.success("أُعيد تقديم طلب الاعتماد");
      renderProfileHeader();
      loadHistory();
    } catch (error) {
      setBusy(submit, false);
      toast.error(error);
    }
  });
}

async function loadHistory() {
  try {
    render($("#history"), statusTimeline(await pharmacies.history(), "pharmacy"));
  } catch (error) {
    render($("#history"), errorState(error));
  }
}

["name", "phone", "address_line"].forEach((key) => $(`#${key}`).addEventListener("input", (event) => (form[key] = event.target.value)));

$("#save").addEventListener("click", async (event) => {
  const save = event.currentTarget;
  if (!locationPicker.validate()) return;
  const hours = readHours($("#form"));
  if (!hours.open_24h && (!hours.opens_at || !hours.closes_at || hours.opens_at === hours.closes_at)) {
    const message = hours.opens_at && hours.opens_at === hours.closes_at ? "وقت الإغلاق يساوي وقت الفتح. إن كانت لا تُغلق فاختر «مفتوحة 24 ساعة»." : "اكتب وقت الفتح ووقت الإغلاق.";
    showFieldErrors($("#form"), { closes_at: message });
    toast.error(message);
    return;
  }
  const created = !pharmacy;
  const changes = created
    ? { ...form, ...hours }
    : {
        ...Object.fromEntries(Object.entries(form).filter(([key, value]) => String(pharmacy[key]) !== value)),
        ...(hoursChanged(pharmacy.opening_hours, hours) ? hours : {}),
      };
  setBusy(save, true);
  try {
    if (created) pharmacy = await pharmacies.create(changes);
    else if (Object.keys(changes).length) pharmacy = await pharmacies.update(changes);
  } catch (error) {
    setBusy(save, false);
    const errors = fieldErrors(error);
    showFieldErrors($("#form"), errors);
    setAlert($("#coordinates-error"), "error", errors.latitude || errors.longitude ? "الإحداثيات غير صالحة." : "");
    toast.error(error);
    return;
  }
  if (created) {
    toast.later("أُنشئ ملف الصيدلية. ارفع الرخصة ليبدأ الاعتماد.");
    location.reload();
    return;
  }
  setBusy(save, false);
  toast.success("حُفظت التغييرات");
  fillForm();
  renderProfileHeader();
});

function fillForm() {
  if (pharmacy) {
    for (const key of FIELDS) form[key] = String(pharmacy[key]);
  }
  render($("#hours"), hoursFields(pharmacy?.opening_hours ?? null));
  wireHours($("#hours"));
  ["name", "phone", "address_line"].forEach((key) => ($(`#${key}`).value = form[key]));
  $("#license").value = pharmacy?.license_number ?? "";
  $("#save").textContent = pharmacy ? "حفظ التغييرات" : "إنشاء ملف الصيدلية";
  locationPicker.drawPlace();
}

async function loadPharmacyProfile() {
  render($("#state"), loading());
  try {
    pharmacy = await pharmacies.me();
  } catch (error) {
    render($("#state"), errorState(error, { retry: true }));
    $("[data-action=retry]", $("#state")).addEventListener("click", loadPharmacyProfile);
    return;
  }
  render($("#state"), "");
  renderProfileHeader();
  $("#layout").hidden = false;
  if (pharmacy) {
    $("#layout").className = "split";
    $("#side").hidden = false;
    setupDocuments(pharmacy.status);
    setupPharmacists();
    loadHistory();
  }
  fillForm();
}

loadPharmacyProfile();
