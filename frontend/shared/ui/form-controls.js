import { $, $$, cx, esc, html, nextElementId, raw, render } from "../dom-helpers.js";
import { icon } from "../icons.js";

function dataAttributes(data) {
  return Object.entries(data).map(([key, value]) => raw(` data-${key}="${esc(value)}"`));
}

export function button(label, {
  variant = "ghost", size, block, icon: name, href, action,
  data = {}, disabled, title, type = "button", className,
} = {}) {
  const classes = cx("btn", `btn--${variant}`, size && `btn--${size}`, block && "btn--block", className);
  const attrs = [
    action ? raw(` data-action="${esc(action)}"`) : "",
    ...dataAttributes(data),
    title ? raw(` title="${esc(title)}"`) : "",
  ];
  const content = html`${name ? icon(name, size === "sm" ? 16 : 18) : ""}${label}`;
  if (href) return html`<a class="${classes}" href="${href}"${attrs}>${content}</a>`;
  return html`<button type="${type}" class="${classes}"${attrs}${disabled ? raw(" disabled") : ""}>${content}</button>`;
}

export function iconButton(name, label, { action, data = {}, danger, disabled, size = 18, className } = {}) {
  const attrs = dataAttributes(data);
  return html`<button type="button" class="${cx("icon-btn", danger && "icon-btn--danger", className)}" aria-label="${label}" title="${label}"${
    action ? raw(` data-action="${esc(action)}"`) : ""
  }${attrs}${disabled ? raw(" disabled") : ""}>${icon(name, size)}</button>`;
}

export function setBusy(buttonElement, busy) {
  if (!buttonElement) return;
  buttonElement.disabled = busy;
  buttonElement.classList.toggle("is-busy", busy);
  const spinner = $(".btn__spinner", buttonElement);
  if (busy && !spinner) buttonElement.insertAdjacentHTML("afterbegin", '<span class="btn__spinner" aria-hidden="true"></span>');
  if (!busy) spinner?.remove();
}

export function switchControl({ checked, label, action, data = {}, disabled }) {
  const attrs = dataAttributes(data);
  return html`<label class="switch"><input type="checkbox" role="switch" aria-label="${label}"${checked ? raw(" checked") : ""}${
    disabled ? raw(" disabled") : ""
  }${action ? raw(` data-switch="${esc(action)}"`) : ""}${attrs}><span class="switch__track"></span></label>`;
}

export function onSwitch(root, handlers) {
  root.addEventListener("change", (event) => {
    const input = event.target.closest("[data-switch]");
    if (input && root.contains(input)) handlers[input.dataset.switch]?.(input);
  });
}

export function wireSegmented(group, onChange) {
  $$(".segmented__item", group).forEach((item) =>
    item.addEventListener("click", () => {
      if (item.classList.contains("is-active")) return;
      $$(".segmented__item", group).forEach((other) => {
        other.classList.toggle("is-active", other === item);
        other.setAttribute("aria-pressed", String(other === item));
      });
      onChange(item.dataset.value);
    }),
  );
}

export function wirePasswordToggles(root = document) {
  $$("[data-action=toggle-password]", root).forEach((toggle) =>
    toggle.addEventListener("click", () => {
      const input = document.getElementById(toggle.getAttribute("aria-controls"));
      const shown = input.type === "password";
      input.type = shown ? "text" : "password";
      toggle.setAttribute("aria-pressed", String(shown));
      const label = input.id === "confirm" ? "تأكيد كلمة المرور" : "كلمة المرور";
      toggle.title = (shown ? "إخفاء " : "إظهار ") + label;
      toggle.setAttribute("aria-label", toggle.title);
      render(toggle, icon(shown ? "eye_off" : "eye"));
    }),
  );
}

export function field(label, name, {
  type = "text", value = "", hint, required, dir, placeholder, multiline,
  min, max, step, maxLength, icon: iconName, disabled, className,
} = {}) {
  const id = nextElementId("f");
  const attrs = [
    dir && raw(` dir="${dir}"`),
    placeholder && raw(` placeholder="${esc(placeholder)}"`),
    min !== undefined && raw(` min="${min}"`),
    max !== undefined && raw(` max="${max}"`),
    step !== undefined && raw(` step="${step}"`),
    maxLength && raw(` maxlength="${maxLength}"`),
    required && raw(" required"),
    disabled && raw(" disabled"),
  ];
  const control = multiline
    ? html`<textarea id="${id}" name="${name}" class="input" rows="2" aria-describedby="${id}-hint"${attrs}>${value}</textarea>`
    : html`<input id="${id}" name="${name}" type="${type}" class="input" value="${value}" aria-describedby="${id}-hint"${attrs}>`;
  return html`<div class="${cx("field", className)}" data-field="${name}">
    <label class="field__label" for="${id}">${label}${required ? html`<span class="field__req" aria-hidden="true">*</span>` : ""}</label>
    <div class="${cx("field__control", iconName && "field__control--icon")}">${iconName ? html`<span class="field__icon">${icon(iconName)}</span>` : ""}${control}</div>
    <span class="field__hint" id="${id}-hint" data-hint="${hint ?? ""}">${hint ?? ""}</span>
  </div>`;
}

export function selectField(label, name, options, { value = "", hint, required, size } = {}) {
  const id = nextElementId("f");
  const item = (option) => html`<option value="${option.value}"${String(option.value) === String(value) ? raw(" selected") : ""}>${option.label}</option>`;
  return html`<div class="field" data-field="${name}">
    ${label ? html`<label class="field__label" for="${id}">${label}${required ? html`<span class="field__req" aria-hidden="true">*</span>` : ""}</label>` : ""}
    <select id="${id}" name="${name}" class="${cx("input", size === "sm" && "input--sm")}"${required ? raw(" required") : ""}${label ? "" : raw(` aria-label="${esc(name)}"`)}>
      ${options.map((option) => (option.options ? html`<optgroup label="${option.group}">${option.options.map(item)}</optgroup>` : item(option)))}
    </select>
    <span class="field__hint" data-hint="${hint ?? ""}">${hint ?? ""}</span>
  </div>`;
}

export function showFieldErrors(root, errors = {}) {
  $$("[data-field]", root).forEach((box) => {
    const message = errors[box.dataset.field];
    const hint = $(".field__hint", box);
    box.classList.toggle("has-error", Boolean(message));
    $("input, select, textarea", box)?.toggleAttribute("aria-invalid", Boolean(message));
    if (hint) hint.textContent = message ?? hint.dataset.hint ?? "";
  });
}

export function stepper(container, { label, value, min, max, onChange }) {
  const id = nextElementId("f");
  render(
    container,
    html`<div class="field">
      <label class="field__label" for="${id}">${label}</label>
      <div class="stepper">
        <button type="button" aria-label="إنقاص" data-step="-1">${icon("minus", 16)}</button>
        <input id="${id}" type="number" inputmode="numeric" min="${min}" max="${max}" step="1" value="${value}">
        <button type="button" aria-label="زيادة" data-step="1">${icon("plus", 16)}</button>
      </div>
    </div>`,
  );
  const input = $("input", container);
  let current = value;
  const clamp = (n) => Math.max(min, Math.min(max, n));
  const sync = () => {
    $("[data-step='-1']", container).disabled = current <= min;
    $("[data-step='1']", container).disabled = current >= max;
  };
  function updateQuantity(n) {
    if (n === current) return;
    current = n;
    input.value = String(n);
    sync();
    onChange(n);
  }
  $$("[data-step]", container).forEach((el) => el.addEventListener("click", () => updateQuantity(clamp(current + Number(el.dataset.step)))));
  input.addEventListener("input", () => {
    const n = Number(input.value);
    if (input.value !== "" && Number.isInteger(n) && n >= min && n <= max) updateQuantity(n);
  });
  input.addEventListener("blur", () => {
    const n = Number(input.value);
    const next = input.value === "" || !Number.isFinite(n) ? current : clamp(Math.trunc(n));
    input.value = String(next);
    updateQuantity(next);
  });
  sync();
}
