import { medicationRequests } from "/api/shared/medication-requests.js";
import { medications } from "/api/shared/medications.js";
import { $, html, render } from "./dom-helpers.js";
import { formatDateTime } from "./display-formats.js";
import { icon } from "./icons.js";
import { createMedicationPicker, medicationLabel } from "./medication-picker.js";
import { errorMessage, fieldErrors } from "./arabic-labels.js";
import { alertBox, badge, button, emptyState, errorState, field, loading, openModal, renderPager, renderTabs, setAlert, setBusy, showFieldErrors, toast, wireSegmented } from "./ui-components.js";

export const REQUEST_TYPE = { SHORTAGE: "دواء ناقص", NEW_MEDICATION: "دواء جديد" };
const REQUEST_STATUS = {
  OPEN: { label: "بانتظار الرد", tone: "amber" },
  RESOLVED: { label: "تمت المعالجة", tone: "green" },
  REJECTED: { label: "مرفوض", tone: "coral" },
};

const requestStatusBadge = (status) => badge(REQUEST_STATUS[status]?.tone, REQUEST_STATUS[status]?.label ?? status);
const requestTypeBadge = (type) => badge("neutral", REQUEST_TYPE[type] ?? type, true);

export const requestSubject = (r) => (r.medication ? medicationLabel(r.medication) : r.medication_name);

export function requestSummary(request, requester = "") {
  return html`<div class="result result--top">
    <span class="tile">${icon(request.request_type === "SHORTAGE" ? "package_open" : "plus", 20)}</span>
    <div class="stack stack--xs">
      <div class="strong"><bdi>${requestSubject(request)}</bdi></div>
      ${request.details ? html`<div class="small soft"><bdi>${request.details}</bdi></div>` : ""}
      <div class="cluster cluster--tight">${requestStatusBadge(request.status)}${requestTypeBadge(request.request_type)}</div>
      ${requester}
      <div class="tiny muted">${formatDateTime(request.created_at)}</div>
    </div>
  </div>`;
}

function adminReply(r) {
  if (r.status === "OPEN") return "";
  const tone = r.status === "REJECTED" ? "error" : "success";
  const text = r.status === "REJECTED" ? `رفضت الإدارة الطلب. السبب: ${r.admin_reply}` : r.admin_reply ? `رد الإدارة: ${r.admin_reply}` : "عالجت الإدارة الطلب.";
  return alertBox(tone, html`${text}<span class="tiny muted block">${formatDateTime(r.answered_at)}</span>`);
}

function foundElsewhere(error) {
  const details = error?.details ?? {};
  const pharmacy = location.pathname.startsWith("/pharmacy");
  if (error?.code === "MEDICATION_EXISTS" && Array.isArray(details.matches) && details.matches.length) {
    const first = details.matches[0];
    return html`<div class="stack stack--xs">
      <span class="semi">الدواء موجود في القائمة. لم يُرسل الطلب.</span>
      <ul class="found-list">${details.matches.map((m) => html`<li><bdi>${m.brand_name} ${m.strength}</bdi></li>`)}</ul>
      <div class="cluster cluster--tight">
        ${pharmacy
          ? button("أضفه إلى مخزونك", { size: "sm", variant: "soft", href: "/pharmacy/inventory" })
          : button("ابحث عنه في الصيدليات", { size: "sm", variant: "soft", icon: "search", href: `/patient/search?q=${encodeURIComponent(first.brand_name)}` })}
        ${button("لا أجده؟ أبلغ عنه كدواء ناقص", { size: "sm", variant: "quiet", action: "as-shortage" })}
      </div>
    </div>`;
  }
  if (error?.code === "MEDICATION_AVAILABLE") {
    const name = details.medication ? medicationLabel(details.medication) : "الدواء";
    if (details.admin_stock !== undefined) {
      return html`<div class="stack stack--xs">
        <span class="semi"><bdi>${name}</bdi> متوفر في مخزون الإدارة (${details.admin_stock} علبة). لم يُرسل الطلب.</span>
        <div>${button("أضفه إلى مخزونك", { size: "sm", variant: "soft", href: "/pharmacy/inventory" })}</div>
      </div>`;
    }
    const where = Array.isArray(details.pharmacies) ? details.pharmacies.join("، ") : "";
    return html`<div class="stack stack--xs">
      <span class="semi"><bdi>${name}</bdi> متوفر الآن${where ? html` في: <bdi>${where}</bdi>` : ""}. لم يُرسل الطلب.</span>
      <div>${button("اطلبه", { size: "sm", variant: "soft", icon: "search", href: details.medication ? `/patient/search?q=${encodeURIComponent(details.medication.brand_name)}` : "/patient/search" })}</div>
    </div>`;
  }
  return null;
}

function openRequestDialog({ type = "SHORTAGE", medication = null, name = "", onCreated } = {}) {
  let kind = type;
  let picked = medication;
  const modal = openModal({
    title: "طلب جديد للإدارة",
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <div class="segmented segmented--block" role="group" aria-label="نوع الطلب" data-slot="kind">
        <button type="button" class="segmented__item${kind === "SHORTAGE" ? " is-active" : ""}" aria-pressed="${kind === "SHORTAGE"}" data-value="SHORTAGE">${icon("package_open", 17)}دواء ناقص</button>
        <button type="button" class="segmented__item${kind === "NEW_MEDICATION" ? " is-active" : ""}" aria-pressed="${kind === "NEW_MEDICATION"}" data-value="NEW_MEDICATION">${icon("plus", 17)}دواء جديد</button>
      </div>
      <p class="small soft" data-slot="explain"></p>
      <div data-slot="shortage"><div data-slot="picker"></div></div>
      <div class="stack" data-slot="new">
        ${field("اسم الدواء", "medication_name", { value: name, dir: "auto", placeholder: "مثل Panadol Extra", maxLength: 150 })}
        ${field("تفاصيل (اختيارية)", "details", { dir: "auto", placeholder: "العيار والشكل والشركة إن عرفتها", maxLength: 300 })}
      </div>
      ${field("ملاحظة للإدارة (اختيارية)", "note", { multiline: true, maxLength: 500, hint: "مثل: بحثت عنه في صيدليات منطقتي ولم أجده" })}
    </div>`,
    footer: html`${button("إلغاء", { variant: "quiet", action: "cancel" })}${button("إرسال الطلب", { variant: "primary", action: "send" })}`,
  });
  const root = modal.root;
  const send = $("[data-action=send]", root);
  const nameInput = $("[name=medication_name]", root);

  function showMedicationPicker() {
    createMedicationPicker($("[data-slot=picker]", root), {
      label: "الدواء من قائمة الأدوية",
      placeholder: "اكتب اسم الدواء",
      value: picked,
      hint: "لا تجده في القائمة؟ اختر «دواء جديد».",
      onSelect: (medication) => {
        picked = medication;
        updateRequestForm();
      },
    });
  }

  function updateRequestForm() {
    const shortage = kind === "SHORTAGE";
    $("[data-slot=shortage]", root).hidden = !shortage;
    $("[data-slot=new]", root).hidden = shortage;
    $("[data-slot=explain]", root).textContent = shortage
      ? "اختر الدواء غير المتوفر للإبلاغ عن نقصه."
      : "أدخل اسم الدواء الذي تريد إضافته إلى القائمة.";
    send.disabled = shortage ? !picked : nameInput.value.trim().length < 2;
  }
  wireSegmented($("[data-slot=kind]", root), (value) => {
    kind = value;
    setAlert($("[data-slot=error]", root), "error", "");
    updateRequestForm();
  });
  nameInput.addEventListener("input", updateRequestForm);
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  send.addEventListener("click", async () => {
    const note = $("[name=note]", root).value.trim();
    const body = { request_type: kind };
    if (kind === "SHORTAGE") {
      body.medication_id = picked.id;
    } else {
      body.medication_name = nameInput.value.trim();
      const details = $("[name=details]", root).value.trim();
      if (details) body.details = details;
    }
    if (note) body.note = note;
    setBusy(send, true);
    try {
      await medicationRequests.create(body);
    } catch (error) {
      setBusy(send, false);
      updateRequestForm();
      const found = foundElsewhere(error);
      if (found) {
        setAlert($("[data-slot=error]", root), "info", found);
        $("[data-action=as-shortage]", root)?.addEventListener("click", () => {
          picked = error.details.matches[0];
          showMedicationPicker();
          $("[data-slot=kind] [data-value=SHORTAGE]", root).click();
        });
        return;
      }
      showFieldErrors(root, fieldErrors(error));
      setAlert($("[data-slot=error]", root), "error", errorMessage(error));
      return;
    }
    modal.close();
    toast.success("أُرسل طلبك للإدارة. يصلك إشعار حين ترد.");
    onCreated();
  });
  showMedicationPicker();
  updateRequestForm();
}

export async function mountMyRequests() {
  const PAGE_SIZE = 10;
  const TABS = [
    { label: "الكل", status: undefined },
    { label: "بانتظار الرد", status: "OPEN" },
    { label: "تمت المعالجة", status: "RESOLVED" },
    { label: "مرفوضة", status: "REJECTED" },
  ];
  let tab = 0;
  let page = 1;
  let requestNumber = 0;

  function drawTabs() {
    renderTabs($("#tabs"), TABS, tab, (next) => {
      tab = next;
      page = 1;
      drawTabs();
      loadMyRequests();
    });
  }

  async function loadMyRequests() {
    const currentRequestNumber = ++requestNumber;
    const box = $("#list");
    render(box, loading());
    render($("#pager"), "");
    let result;
    try {
      result = await medicationRequests.mine({ status: TABS[tab].status, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE });
    } catch (error) {
      if (currentRequestNumber !== requestNumber) return;
      render(box, errorState(error, { retry: true }));
      $("[data-action=retry]", box).addEventListener("click", loadMyRequests);
      return;
    }
    if (currentRequestNumber !== requestNumber) return;
    render(
      box,
      result.items.length === 0
        ? html`<div class="card">${emptyState({
            icon: "inbox",
            title: tab === 0 ? "لم ترسل طلبات للإدارة بعد" : "لا طلبات هنا",
            hint: "دواء لا تجده متوفرًا، أو دواء غير موجود في القائمة؟ أرسل طلبًا للإدارة.",
          })}</div>`
        : html`<div class="stack stack--sm">${result.items.map(
            (r) => html`<div class="card"><div class="card__body stack stack--sm">
              ${requestSummary(r)}
              ${r.note ? html`<p class="small soft">ملاحظتك: ${r.note}</p>` : ""}
              ${adminReply(r)}
            </div></div>`,
          )}</div>`,
    );
    renderPager($("#pager"), { page, pageSize: PAGE_SIZE, total: result.total }, (next) => {
      page = next;
      loadMyRequests();
    });
  }

  $("#new").addEventListener("click", () => openRequestDialog({ onCreated: loadMyRequests }));
  drawTabs();
  await loadMyRequests();

  const params = new URLSearchParams(location.search);
  const type = params.get("type");
  if (type === "SHORTAGE" || type === "NEW_MEDICATION") {
    let medication = null;
    if (type === "SHORTAGE" && params.get("medication")) {
      medication = await medications.get(params.get("medication")).catch(() => null);
    }
    history.replaceState(null, "", location.pathname + location.hash);
    openRequestDialog({ type, medication, name: params.get("name") ?? "", onCreated: loadMyRequests });
  }
}
