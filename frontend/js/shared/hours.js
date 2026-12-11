/**
 * [قرار المستخدم] دوام الصيدلية في الواجهة:
 *   openNowBadge(p)     شارة «مفتوحة الآن حتى 10:00 م» أو «مغلقة، تفتح غدًا 9:00 ص».
 *   hoursFields(h)      حقول الدوام في نموذج ملف الصيدلية، و readHours(form) لقراءتها.
 *
 * «مفتوحة الآن» يحسبها الخادم بتوقيت المنصة (open_now)، والواجهة تكتبها فقط.
 */

import { $, $$, html, raw } from "./dom.js";
import { formatClock } from "./format.js";
import { weekdays } from "./text.js";
import { badge } from "./ui.js";

const dayName = (iso) => weekdays.find((d) => d.value === iso)?.label ?? "";

/** «12:00 ص» يُقرأ ظهرًا عند كثيرين؛ منتصف الليل بالكلمات أوضح. */
const clock = (hhmm) => (hhmm === "00:00" ? "منتصف الليل" : formatClock(hhmm));

function when(status) {
  const { changes_at: at, changes_in_days: days, changes_weekday: weekday } = status;
  if (days === 0 || (days === 1 && at < "06:00" && status.is_open)) return clock(at);
  if (days === 1) return at === "00:00" ? "منتصف الليل" : `غدًا ${clock(at)}`;
  return `${dayName(weekday)} ${clock(at)}`;
}

/** نص الحالة الآن، أو null لصيدلية لم تكتب دوامها بعد. */
export function openNowText(open) {
  if (!open) return null;
  if (open.is_open) return open.changes_at === null ? "مفتوحة 24 ساعة" : `مفتوحة الآن حتى ${when(open)}`;
  return `مغلقة، تفتح ${when(open)}`;
}

export function openNowBadge(pharmacy) {
  const text = openNowText(pharmacy.open_now);
  if (!text) return "";
  return badge(pharmacy.open_now.is_open ? "green" : "coral", text);
}

// ----------------------------------------------------------------------------- النموذج

/** حقول الدوام. hours: القيمة الحالية أو null (صيدلية جديدة: 9 صباحًا إلى 10 مساءً والجمعة عطلة). */
export function hoursFields(hours) {
  const value = hours ?? { open_24h: false, opens_at: "09:00", closes_at: "22:00", closed_days: [5] };
  const tip = "اترك الأيام بلا اختيار إن كانت الصيدلية تعمل كل يوم. وإن كانت تُغلق بعد منتصف الليل فاكتب وقت الإغلاق كما هو (مثلًا 2:00 ص).";
  return html`<fieldset class="hours" data-hours>
    <legend class="hours__title">الدوام<span class="field__req" aria-hidden="true">*</span></legend>
    <label class="check"><input type="checkbox" name="open_24h"${value.open_24h ? raw(" checked") : ""}><span>مفتوحة 24 ساعة</span></label>
    <div class="grid grid--2 grid--keep hours__times">
      <div class="field" data-field="opens_at">
        <label class="field__label" for="opens_at">تفتح الساعة</label>
        <div class="field__control"><input class="input" type="time" id="opens_at" name="opens_at" value="${value.opens_at ?? "09:00"}"></div>
        <span class="field__hint" data-hint=""></span>
      </div>
      <div class="field" data-field="closes_at">
        <label class="field__label" for="closes_at">تُغلق الساعة</label>
        <div class="field__control"><input class="input" type="time" id="closes_at" name="closes_at" value="${value.closes_at ?? "22:00"}"></div>
        <span class="field__hint" data-hint=""></span>
      </div>
    </div>
    <div class="field" data-field="closed_days">
      <span class="field__label">أيام العطلة</span>
      <div class="day-picks">
        ${weekdays.map(
          (d) => html`<label class="day-pick"><input type="checkbox" name="closed_days" value="${d.value}"${value.closed_days.includes(d.value) ? raw(" checked") : ""}><span>${d.label}</span></label>`,
        )}
      </div>
      <span class="field__hint" data-hint="${tip}">${tip}</span>
    </div>
  </fieldset>`;
}

/** يربط خانة «24 ساعة» بحقلي الوقت: تُعطَّلان حين تُختار. */
export function wireHours(root) {
  const box = $("[data-hours]", root);
  if (!box) return;
  const always = $("[name=open_24h]", box);
  const sync = () => {
    $$(".hours__times input", box).forEach((input) => {
      input.disabled = always.checked;
    });
    $(".hours__times", box).classList.toggle("is-off", always.checked);
  };
  always.addEventListener("change", sync);
  sync();
}

/** قيم الدوام من النموذج كما يقبلها الخادم. */
export function readHours(root) {
  const box = $("[data-hours]", root);
  const open24 = $("[name=open_24h]", box).checked;
  return {
    open_24h: open24,
    opens_at: open24 ? null : $("[name=opens_at]", box).value || null,
    closes_at: open24 ? null : $("[name=closes_at]", box).value || null,
    closed_days: $$("[name=closed_days]:checked", box).map((input) => Number(input.value)),
  };
}

/** هل تغيّر الدوام عمّا هو محفوظ؟ */
export function hoursChanged(saved, next) {
  if (!saved) return true;
  return (
    saved.open_24h !== next.open_24h ||
    (saved.opens_at ?? null) !== next.opens_at ||
    (saved.closes_at ?? null) !== next.closes_at ||
    [...saved.closed_days].sort().join() !== [...next.closed_days].sort().join()
  );
}
