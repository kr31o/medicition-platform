import { $, $$, cx, html, nextElementId, render } from "./dom-helpers.js";
import { button, field, iconButton, setBusy } from "./ui/form-controls.js";
import { toast } from "./ui/feedback.js";

export * from "./ui/form-controls.js";
export * from "./ui/feedback.js";

export function renderTabs(container, tabs, value, onChange) {
  render(
    container,
    html`<div class="tabs" role="tablist">${tabs.map(
      (tab, index) => html`<button type="button" role="tab" aria-selected="${index === value}" class="${cx("tab", index === value && "is-active")}" data-tab="${index}">
        ${tab.label}${tab.count ? html`<span class="${cx("tab__count", tab.countTone && `tab__count--${tab.countTone}`)}">${tab.count}</span>` : ""}
      </button>`,
    )}</div>`,
  );
  $$("[data-tab]", container).forEach((el) => el.addEventListener("click", () => onChange(Number(el.dataset.tab))));
}

export function renderPager(container, { page, pageSize, total, bare = false }, onChange) {
  if (total <= pageSize) {
    render(container, "");
    return;
  }
  const pages = Math.ceil(total / pageSize);
  const from = (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  render(
    container,
    html`<div class="${cx("pager", bare && "pager--bare")}">
      <span class="num">${from}–${to} من ${total}</span>
      <div class="pager__nav">
        ${iconButton("chevron_right", "الصفحة السابقة", { action: "prev", disabled: page <= 1, size: 20 })}
        <span class="num">صفحة ${page} من ${pages}</span>
        ${iconButton("chevron_left", "الصفحة التالية", { action: "next", disabled: page >= pages, size: 20 })}
      </div>
    </div>`,
  );
  $("[data-action=prev]", container).addEventListener("click", () => onChange(page - 1));
  $("[data-action=next]", container).addEventListener("click", () => onChange(page + 1));
}

export function openModal({ title, body, footer, size, kind = "modal", onClose }) {
  const previous = document.activeElement;
  const overflow = document.body.style.overflow;
  const titleId = nextElementId("t");
  const backdrop = document.createElement("div");
  const centered = kind === "modal" && size === "sm";
  backdrop.className = cx("modal-backdrop", centered && "modal-backdrop--center");
  const shell = html`<div class="${cx("modal", size && `modal--${size}`, kind === "drawer" && "modal--drawer")}" role="dialog" aria-modal="true" aria-labelledby="${titleId}" tabindex="-1">
      <div class="modal__head"><h2 id="${titleId}">${title}</h2>${iconButton("x", "إغلاق", { action: "close", size: 20 })}</div>
      <div class="modal__body">${body}</div>
      ${footer ? html`<div class="modal__foot">${footer}</div>` : ""}
    </div>`;
  render(backdrop, shell);
  document.body.append(backdrop);
  document.body.style.overflow = "hidden";
  const dialog = backdrop.firstElementChild;

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", onKey);
    backdrop.remove();
    document.body.style.overflow = overflow;
    previous?.focus?.({ preventScroll: true });
    onClose?.();
  };
  const onKey = (event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") {
      const items = $$('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])', dialog).filter(
        (el) => !el.disabled && el.offsetParent !== null,
      );
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  };
  document.addEventListener("keydown", onKey);
  backdrop.addEventListener("mousedown", (event) => event.target === backdrop && close());
  $("[data-action=close]", dialog).addEventListener("click", close);
  ($("input, select, textarea", dialog) ?? dialog).focus({ preventScroll: true });
  return { root: dialog, close };
}

export function confirmDialog({ title, message, confirmLabel, danger, reason, onConfirm }) {
  const body = html`<div class="stack">
    ${message ? html`<p class="soft">${message}</p>` : ""}
    ${reason ? field(reason.label, "reason", { multiline: true, required: reason.required, hint: reason.required ? "3 أحرف على الأقل" : "اختياري", maxLength: 500 }) : ""}
  </div>`;
  const footer = html`${button("تراجع", { variant: "quiet", action: "close" })}${button(confirmLabel, { variant: danger ? "danger" : "primary", action: "confirm" })}`;
  const modal = openModal({ title, body, footer, size: "sm" });
  const ok = $("[data-action=confirm]", modal.root);
  const text = $("textarea", modal.root);
  const valid = () => !reason?.required || (text?.value.trim().length ?? 0) >= 3;
  ok.disabled = !valid();
  text?.addEventListener("input", () => (ok.disabled = !valid()));
  $(".modal__foot [data-action=close]", modal.root).addEventListener("click", modal.close);
  ok.addEventListener("click", async () => {
    setBusy(ok, true);
    try {
      await onConfirm(text?.value.trim() ?? "");
      modal.close();
    } catch (error) {
      setBusy(ok, false);
      ok.disabled = !valid();
      toast.error(error);
    }
  });
  return modal;
}
