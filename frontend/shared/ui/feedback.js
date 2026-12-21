import { $, cx, html, render } from "../dom-helpers.js";
import { icon } from "../icons.js";
import { errorMessage } from "../arabic-labels.js";
import { button } from "./form-controls.js";

export const badge = (tone, text, plain = false) => html`<span class="${cx("badge", `badge--${tone ?? "neutral"}`, plain && "badge--plain")}">${text}</span>`;

const ALERT_ICONS = { info: "info", success: "check", warning: "triangle_alert", error: "circle_alert", note: "info" };

export function alertBox(tone, body, { action, className } = {}) {
  return html`<div class="${cx("alert", `alert--${tone}`, className)}" role="${tone === "error" ? "alert" : "status"}">
    <span class="alert__icon">${icon(ALERT_ICONS[tone])}</span>
    <div class="alert__body">${body}</div>
    ${action ? html`<div class="alert__action">${action}</div>` : ""}
  </div>`;
}

export function setAlert(box, tone, message) {
  box.hidden = !message;
  render(box, message ? alertBox(tone, message) : "");
}

export const loading = (label = "جارٍ التحميل…") =>
  html`<div class="loading" role="status"><span class="capsule-loader" aria-hidden="true"></span><span>${label}</span></div>`;

export function emptyState({ icon: name = "inbox", title, hint, action } = {}) {
  return html`<div class="empty">
    <span class="empty__icon">${icon(name, 30)}</span>
    <p class="empty__title">${title}</p>
    ${hint ? html`<p class="small">${hint}</p>` : ""}
    ${action ?? ""}
  </div>`;
}

export function errorState(error, { retry = false } = {}) {
  return alertBox("error", errorMessage(error), { action: retry ? button("إعادة المحاولة", { size: "sm", action: "retry" }) : null });
}

const TOAST_ICONS = { success: "check", info: "info", error: "circle_alert" };
const FLASH_KEY = "medplat.flash";

function showToast(message, tone) {
  let box = $(".toasts");
  if (!box) {
    box = document.createElement("div");
    box.className = "toasts";
    box.setAttribute("aria-live", "polite");
    document.body.append(box);
  }
  while (box.children.length >= 3) box.firstElementChild.remove();
  const item = document.createElement("div");
  item.className = `toast toast--${tone}`;
  item.setAttribute("role", tone === "error" ? "alert" : "status");
  render(item, html`${icon(TOAST_ICONS[tone])}<span>${message}</span><button type="button" class="toast__close" aria-label="إغلاق">${icon("x", 14)}</button>`);
  $(".toast__close", item).addEventListener("click", () => item.remove());
  box.append(item);
  setTimeout(() => item.remove(), tone === "error" ? 6000 : 3500);
}

export const toast = {
  success: (message) => showToast(message, "success"),
  info: (message) => showToast(message, "info"),
  error: (error) => showToast(typeof error === "string" ? error : errorMessage(error), "error"),
  later(message, tone = "success") {
    try {
      sessionStorage.setItem(FLASH_KEY, JSON.stringify({ message, tone }));
    } catch {
    }
  },
};

export function showFlash() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(FLASH_KEY) ?? "null");
    sessionStorage.removeItem(FLASH_KEY);
    if (saved) showToast(saved.message, saved.tone);
  } catch {
  }
}
