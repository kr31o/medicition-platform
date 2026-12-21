import { $, $$, cx, html, render } from "./dom-helpers.js";
import { packUnit, weekdays } from "./arabic-labels.js";
import { button, field, iconButton, setAlert } from "./ui-components.js";

export function doseTimingFields(unit) {
  return html`<div class="field">
    <span class="field__label">الأيام</span>
    <div class="chips" role="group" aria-label="الأيام" data-slot="days"></div>
  </div>
  <div class="field">
    <span class="field__label">الأوقات والكمية في كل جرعة (${packUnit[unit] ?? unit})</span>
    <div class="stack stack--sm">
      <div class="stack stack--sm" data-slot="times"></div>
      <div data-slot="duplicate" hidden></div>
      <div>${button("إضافة وقت", { size: "sm", variant: "soft", icon: "plus", action: "add-time" })}</div>
    </div>
  </div>`;
}

export function bindDoseTiming(root, initial, { reuseLastDose = false, onValidity }) {
  let days = initial ? [...initial.days_of_week] : [1, 2, 3, 4, 5, 6, 7];
  const times = initial?.times.map((entry) => ({
    time: String(entry.time).slice(0, 5),
    dose_amount: String(entry.dose_amount),
  })) ?? [{ time: "08:00", dose_amount: "1" }];
  const addTime = $("[data-action=add-time]", root);
  let duplicate = false;

  function renderWeekdays() {
    render(
      $("[data-slot=days]", root),
      weekdays.map(
        (d) => html`<button type="button" class="${cx("chip-toggle", days.includes(d.value) && "is-active")}" aria-pressed="${days.includes(d.value)}" data-day="${d.value}">${d.label}</button>`,
      ),
    );
    $$("[data-day]", root).forEach((el) =>
      el.addEventListener("click", () => {
        const value = Number(el.dataset.day);
        if (!days.includes(value)) days = [...days, value];
        else if (days.length > 1) days = days.filter((d) => d !== value);
        renderWeekdays();
      }),
    );
  }

  function checkDuplicateTimes() {
    duplicate = new Set(times.map((entry) => entry.time)).size !== times.length;
    setAlert($("[data-slot=duplicate]", root), "warning", duplicate ? "وقت مكرر." : "");
    onValidity?.(!duplicate);
  }

  function renderDoseTimes() {
    render(
      $("[data-slot=times]", root),
      times.map(
        (t, index) => html`<div class="time-row" data-row="${index}">
          ${field("الوقت", "time", { type: "time", value: t.time })}
          ${field("الكمية", "dose_amount", { type: "number", value: t.dose_amount, min: 0.25, step: 0.25 })}
          ${iconButton("trash_2", "حذف", { danger: true, disabled: times.length === 1, data: { remove: index } })}
        </div>`,
      ),
    );
    $$("[data-row]", root).forEach((row) => {
      const entry = times[Number(row.dataset.row)];
      $("[name=time]", row).addEventListener("input", (event) => {
        entry.time = event.target.value;
        checkDuplicateTimes();
      });
      $("[name=dose_amount]", row).addEventListener("input", (event) => (entry.dose_amount = event.target.value));
    });
    $$("[data-remove]", root).forEach((el) =>
      el.addEventListener("click", () => {
        times.splice(Number(el.dataset.remove), 1);
        renderDoseTimes();
      }),
    );
    addTime.disabled = times.length >= 12;
    checkDuplicateTimes();
  }

  addTime.addEventListener("click", () => {
    const amount = reuseLastDose ? times.at(-1)?.dose_amount ?? "1" : "1";
    times.push({ time: "20:00", dose_amount: amount });
    renderDoseTimes();
  });

  renderWeekdays();
  renderDoseTimes();
  return {
    valid: () => !duplicate,
    read: () => ({ days_of_week: [...days], times: times.map((entry) => ({ ...entry })) }),
  };
}
