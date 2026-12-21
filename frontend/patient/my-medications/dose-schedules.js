import { health } from "/api/patient/health.js";
import { $, $$, cx, html } from "../../shared/dom-helpers.js";
import { count, formatClock, formatDate } from "../../shared/display-formats.js";
import { weekdays } from "../../shared/arabic-labels.js";
import { badge, button, confirmDialog, emptyState, toast } from "../../shared/ui-components.js";
import { openScheduleDialog } from "./schedule-dialog.js";

const SCHEDULE_STATUS = {
  PROPOSED: { label: "بانتظار موافقتك", tone: "blue" },
  ACTIVE: { label: "نشط", tone: "green" },
  PAUSED: { label: "موقوف مؤقتًا", tone: "amber" },
  ENDED: { label: "منتهٍ", tone: "neutral" },
  DISMISSED: { label: "لم يُعتمد", tone: "neutral" },
};
const OPEN = ["ACTIVE", "PAUSED"];
const CLOSED = ["ENDED", "DISMISSED"];
const ORDER = { PROPOSED: 0, ACTIVE: 1, PAUSED: 1, ENDED: 2, DISMISSED: 2 };

function durationDays(schedule) {
  if (!schedule.end_date) return null;
  return Math.round((Date.parse(schedule.end_date) - Date.parse(schedule.start_date)) / 86_400_000) + 1;
}

function scheduleCard(schedule, med) {
  const days =
    schedule.days_of_week.length === 7
      ? "يوميًا"
      : weekdays
          .filter((d) => schedule.days_of_week.includes(d.value))
          .map((d) => d.label)
          .join("، ");
  const status = SCHEDULE_STATUS[schedule.status] ?? { label: schedule.status, tone: "neutral" };
  const proposed = schedule.status === "PROPOSED";
  const duration = durationDays(schedule);
  return html`<div class="${cx("card", CLOSED.includes(schedule.status) && "card--dim", proposed && "card--proposed")}">
    <div class="card__body stack stack--sm">
      <div class="between">
        ${badge(status.tone, status.label)}
        <span class="tiny muted">${proposed
          ? duration ? `المدة: ${count(duration, "day")} تبدأ يوم التفعيل` : "بلا تاريخ نهاية، يبدأ يوم التفعيل"
          : `من ${formatDate(schedule.start_date)}${schedule.end_date ? ` إلى ${formatDate(schedule.end_date)}` : ""}`}</span>
      </div>
      ${schedule.proposed_by ? html`<div class="small soft">${proposed ? "اقترحته" : "من اقتراح"} <bdi class="semi">${schedule.proposed_by}</bdi></div>` : ""}
      <div class="strong">${days}</div>
      <div class="cluster">${schedule.times.map((t) => badge("blue", `${formatClock(t.time)} · ${count(t.dose_amount, med.unit)}`, true))}</div>
      ${schedule.instructions ? html`<p class="small soft">${schedule.proposed_by ? "تعليمات الصيدلي" : "ملاحظة"}: ${schedule.instructions}</p>` : ""}
      ${proposed
        ? html`<p class="small soft">${med.schedules.some((item) => OPEN.includes(item.status))
              ? "يبقى جدولك الحالي كما هو ما لم توافق على استبداله."
              : "لن تبدأ تذكيرات هذا الجدول إلا بعد موافقتك."}</p>
          <div class="cluster card-actions">
            ${button("الموافقة والتفعيل", { size: "sm", variant: "primary", icon: "check", disabled: med.status !== "ACTIVE", data: { activate: schedule.id } })}
            ${button("رفض الاقتراح", { size: "sm", variant: "outline", data: { schedule: schedule.id, status: "DISMISSED" } })}
          </div>
          ${med.status !== "ACTIVE" ? html`<p class="tiny muted">الدواء موقوف: أعد تفعيله أولًا.</p>` : ""}`
        : OPEN.includes(schedule.status)
        ? html`<div class="cluster card-actions">
            ${button("تعديل المواعيد", { size: "sm", variant: "soft", icon: "pencil", data: { edit: schedule.id } })}
            ${schedule.status === "ACTIVE"
              ? button("إيقاف مؤقت", { size: "sm", variant: "outline", data: { schedule: schedule.id, status: "PAUSED" } })
              : button("استئناف", { size: "sm", variant: "primary", data: { schedule: schedule.id, status: "ACTIVE" } })}
            ${button("إنهاء الجدول", { size: "sm", variant: "danger-outline", data: { schedule: schedule.id, status: "ENDED" } })}
          </div>`
        : ""}
    </div>
  </div>`;
}

export function doseSchedules(med) {
  const open = med.schedules.find((s) => OPEN.includes(s.status));
  const schedules = [...med.schedules].sort((a, b) => ORDER[a.status] - ORDER[b.status]);
  return html`<section class="section">
    <div class="section__head">
      <h2>جدول الجرعات</h2>
      ${!open && med.status === "ACTIVE" ? button("جدول جديد", { variant: "primary", size: "sm", icon: "plus", action: "new-schedule" }) : ""}
    </div>
    ${med.schedules.length === 0
      ? html`<div class="card">${emptyState({ icon: "calendar_clock", title: "لا يوجد جدول", hint: "أنشئ جدولًا لتصلك تذكيرات بمواعيد الجرعات." })}</div>`
      : html`<div class="stack stack--sm">${schedules.map((schedule) => scheduleCard(schedule, med))}</div>`}
  </section>`;
}

export function bindScheduleActions(med, onChanged) {
  $("[data-action=new-schedule]")?.addEventListener("click", () => openScheduleDialog(med, onChanged));
  for (const editButton of $$("[data-edit]")) {
    editButton.addEventListener("click", () => {
      const current = med.schedules.find((schedule) => schedule.id === editButton.dataset.edit);
      if (current) openScheduleDialog(med, onChanged, current);
    });
  }
  for (const approvalButton of $$("[data-activate]")) {
    approvalButton.addEventListener("click", () => confirmScheduleActivation(med, approvalButton.dataset.activate, onChanged));
  }
  for (const statusButton of $$("[data-schedule]")) {
    const { schedule, status } = statusButton.dataset;
    statusButton.addEventListener("click", () => changeScheduleStatus(schedule, status, onChanged));
  }
}

function changeScheduleStatus(scheduleId, status, onChanged) {
  async function saveStatus() {
    await health.updateSchedule(scheduleId, { status });
    toast.success(status === "DISMISSED" ? "رُفض الاقتراح" : "حُدّث الجدول");
    await onChanged();
  }
  if (status === "DISMISSED") {
    confirmDialog({
      title: "رفض الجدول المقترح؟",
      message: "يبقى الاقتراح في السجل من دون تذكيرات. لا يتغير أي جدول آخر، ولن تتمكن من تفعيل هذا الاقتراح لاحقًا.",
      confirmLabel: "رفض الاقتراح",
      onConfirm: saveStatus,
    });
    return;
  }
  if (status === "ENDED") {
    confirmDialog({
      title: "إنهاء الجدول؟",
      message: "لا يمكن إعادة فتح جدول منتهٍ، لكن يمكنك إنشاء جدول جديد.",
      confirmLabel: "إنهاء",
      danger: true,
      onConfirm: saveStatus,
    });
    return;
  }
  $$("[data-schedule]").forEach((button) => (button.disabled = true));
  saveStatus().catch((error) => {
    toast.error(error);
    $$("[data-schedule]").forEach((button) => (button.disabled = false));
  });
}

function confirmScheduleActivation(med, scheduleId, onChanged) {
  const proposed = med.schedules.find((schedule) => schedule.id === scheduleId && schedule.status === "PROPOSED");
  if (!proposed || med.status !== "ACTIVE") return;
  const current = med.schedules.find((schedule) => OPEN.includes(schedule.status));
  const medicationName = `${med.brand_name} ${med.strength}`;
  const reminderTimes = proposed.times.map((dose) => formatClock(dose.time)).join("، ");
  const currentStatus = current?.status === "PAUSED" ? "الموقوف مؤقتًا" : "الحالي";

  confirmDialog({
    title: current ? "استبدال جدول الجرعات؟" : "تفعيل جدول الجرعات؟",
    message: html`<span class="strong block"><bdi>${medicationName}</bdi></span>
      <span class="block">المواعيد المقترحة بتوقيت عمّان: ${reminderTimes}</span>
      <span class="block">${current
        ? `ستنهي جدولك ${currentStatus} وتبدأ مواعيد الصيدلية من اليوم. يبقى سجل الجرعات السابقة محفوظًا.`
        : "ستبدأ تذكيرات هذا الجدول من اليوم. تأكد من مطابقة المواعيد والكميات لوصفتك."}</span>`,
    confirmLabel: current ? "إنهاء جدولي وتفعيل المقترح" : "أوافق وأفعّل الجدول",
    onConfirm: async () => {
      const change = { status: "ACTIVE" };
      if (current) change.replace_open = true;
      await health.updateSchedule(scheduleId, change);
      toast.success("فُعّل الجدول بموافقتك");
      await onChanged();
    },
  });
}
