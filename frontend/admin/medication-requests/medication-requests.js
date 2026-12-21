import { medicationRequests } from "/api/admin/medication-requests.js";
import { $, $$, html, render } from "../../shared/dom-helpers.js";
import { formatDateTime } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { startPage } from "../../shared/page-layout.js";
import { REQUEST_TYPE, requestSubject, requestSummary } from "../../shared/medication-requests.js";
import { alertBox, button, confirmDialog, emptyState, errorState, loading, renderPager, renderTabs, toast } from "../../shared/ui-components.js";

await startPage("ADMIN");

const PAGE_SIZE = 10;
const TABS = [
  { status: "OPEN", label: "بانتظار الرد" },
  { status: "RESOLVED", label: "تمت المعالجة" },
  { status: "REJECTED", label: "مرفوضة" },
];
const ROLE = { PATIENT: { label: "مريض", icon: "user_round" }, PHARMACY: { label: "صيدلية", icon: "store" } };

let tab = 0;
let page = 1;
let requestNumber = 0;
let items = [];
let counts = {};

function drawTabs() {
  renderTabs(
    $("#tabs"),
    TABS.map((t) => ({ label: t.label, count: counts[t.status], countTone: t.status === "OPEN" ? "amber" : undefined })),
    tab,
    (next) => {
      tab = next;
      page = 1;
      drawTabs();
      loadMedicationRequests();
    },
  );
}

async function loadCounts() {
  try {
    counts = await medicationRequests.summary();
  } catch {
    counts = {};
  }
  drawTabs();
}

function requesterInfo(requester) {
  const role = ROLE[requester.role];
  return html`<div class="small soft">${icon(role.icon, 14)} ${role.label}: <span class="semi">${requester.name}</span></div>`;
}

function answerCard(r) {
  if (r.status === "OPEN") return "";
  const text = r.status === "REJECTED" ? `السبب: ${r.admin_reply}` : r.admin_reply ? `ردك: ${r.admin_reply}` : "بلا رد مكتوب.";
  return alertBox(r.status === "REJECTED" ? "error" : "success", html`${text}<span class="tiny muted block">${formatDateTime(r.answered_at)}</span>`);
}

function confirmRequestAnswer(r, action) {
  const reject = action === "reject";
  confirmDialog({
    title: reject ? "رفض الطلب؟" : "تمت معالجة الطلب؟",
    message: `${REQUEST_TYPE[r.request_type]}: ${requestSubject(r)} — من ${r.requester.name}. ${reject ? "يصله الرفض وسببه إشعارًا." : "يصله إشعار بأن طلبه عولج، ومعه ردك إن كتبته."}`,
    confirmLabel: reject ? "رفض" : "تمت المعالجة",
    danger: reject,
    reason: reject ? { label: "سبب الرفض (يراه صاحب الطلب)", required: true } : { label: "ردك (اختياري، يراه صاحب الطلب)", required: false },
    onConfirm: async (reply) => {
      await (reject ? medicationRequests.reject(r.id, reply) : medicationRequests.resolve(r.id, reply || undefined));
      toast.success(reject ? "رُفض الطلب، وأُبلغ صاحبه" : "عُلّم الطلب «تمت المعالجة»، وأُبلغ صاحبه");
      loadCounts();
      loadMedicationRequests();
    },
  });
}

async function loadMedicationRequests() {
  const currentRequestNumber = ++requestNumber;
  const box = $("#list");
  render(box, loading());
  render($("#pager"), "");
  let result;
  try {
    result = await medicationRequests.all({
      status: TABS[tab].status,
      request_type: $("#type").value || undefined,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    });
  } catch (error) {
    if (currentRequestNumber !== requestNumber) return;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", loadMedicationRequests);
    return;
  }
  if (currentRequestNumber !== requestNumber) return;
  items = result.items;
  render(
    box,
    items.length === 0
      ? html`<div class="card">${emptyState({ icon: "inbox", title: tab === 0 ? "لا طلبات بانتظار الرد" : "لا طلبات هنا" })}</div>`
      : html`<div class="stack stack--sm">${items.map(
          (r, index) => html`<div class="card"><div class="card__body stack stack--sm">
            ${requestSummary(r, requesterInfo(r.requester))}
            ${r.note ? html`<p class="small soft">ملاحظته: ${r.note}</p>` : ""}
            ${answerCard(r)}
            ${
              r.status === "OPEN"
                ? html`<div class="cluster" style="justify-content: flex-end">
                    ${r.request_type === "NEW_MEDICATION"
                      ? button("أضفه إلى الأدوية", {
                          size: "sm",
                          variant: "soft",
                          icon: "plus",
                          href: `/admin/medications?${new URLSearchParams({ new: r.medication_name ?? "", request: r.id })}`,
                        })
                      : ""}
                    ${button("رفض", { size: "sm", variant: "danger-outline", data: { reject: index } })}
                    ${button("تمت المعالجة", { size: "sm", variant: "primary", data: { resolve: index } })}
                  </div>`
                : ""
            }
          </div></div>`,
        )}</div>`,
  );
  $$("[data-resolve]", box).forEach((el) => el.addEventListener("click", () => confirmRequestAnswer(items[Number(el.dataset.resolve)], "resolve")));
  $$("[data-reject]", box).forEach((el) => el.addEventListener("click", () => confirmRequestAnswer(items[Number(el.dataset.reject)], "reject")));
  renderPager($("#pager"), { page, pageSize: PAGE_SIZE, total: result.total }, (next) => {
    page = next;
    loadMedicationRequests();
  });
}

$("#type").addEventListener("change", () => {
  page = 1;
  loadMedicationRequests();
});
drawTabs();
loadCounts();
loadMedicationRequests();
