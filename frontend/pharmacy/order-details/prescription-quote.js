import { inventory } from "/api/pharmacy/inventory.js";
import { orders } from "/api/pharmacy/orders.js";
import { $, $$, debounce, html, render } from "../../shared/dom-helpers.js";
import { count, formatMoney } from "../../shared/display-formats.js";
import { icon } from "../../shared/icons.js";
import { alternativeOf } from "../../shared/medication-picker.js";
import { dosageForm, errorMessage } from "../../shared/arabic-labels.js";
import { button, errorState, field, iconButton, loading, setAlert, setBusy, toast } from "../../shared/ui-components.js";

export function mountQuoteBuilder(container, { order, onQuoted }) {
  let lines = [];
  let missing = [];
  let requestNumber = 0;

  render(
    container,
    html`<div class="card">
      <div class="card__head">
        <div>
          <h3>أدوية الوصفة</h3>
          <div class="small muted">اقرأ الوصفة، واختر ما عندك من مخزونك بكمياته، واكتب ما ليس عندك.</div>
        </div>
      </div>
      <div class="card__body stack">
        <div data-slot="error" hidden></div>
        ${field("ابحث في مخزونك", "q", { icon: "search", dir: "auto", placeholder: "اسم الدواء كما في الوصفة" })}
        <div data-slot="results"></div>
        <div data-slot="lines"></div>
        <div class="field">
          <span class="field__label">ليس عندي (من الوصفة)</span>
          <div class="inline-form">
            <div class="field"><div class="field__control"><input class="input" name="missing" dir="auto" maxlength="150" placeholder="مثل: Augmentin 1 g" aria-label="اسم دواء ليس عندك"></div></div>
            ${button("إضافة", { variant: "outline", action: "add-missing", className: "btn--tall" })}
          </div>
          <div class="cluster" data-slot="missing" style="margin-top: 8px"></div>
        </div>
        <div class="between quote-total"><span class="semi">الإجمالي</span><span class="price" data-slot="total"></span></div>
        <div>${button("إرسال العرض للمريض", { variant: "primary", icon: "send", action: "send-quote" })}</div>
      </div>
    </div>`,
  );
  const box = container.firstElementChild;
  const send = $("[data-action=send-quote]", box);
  const errorBox = $("[data-slot=error]", box);
  const qInput = $("[name=q]", box);
  const missingInput = $("[name=missing]", box);

  const lineTotal = (line) => Number(line.item.unit_price) * line.quantity;
  const maxFor = (item) => Math.max(1, Math.min(100, item.quantity));

  function drawLines() {
    render(
      $("[data-slot=lines]", box),
      lines.length === 0
        ? html`<p class="small muted">لم تختر أدوية بعد.</p>`
        : html`<div class="rows quote-lines">${lines.map(
            (line, index) => html`<div class="row quote-line" data-line="${index}">
              <div class="grow">
                <div class="semi"><bdi>${line.item.medication.brand_name} ${line.item.medication.strength}</bdi></div>
                <div class="tiny muted">${dosageForm[line.item.medication.dosage_form] ?? line.item.medication.dosage_form} · ${formatMoney(line.item.unit_price, line.item.currency)} للعلبة · عندك ${count(line.item.quantity, "box")}</div>
              </div>
              <label class="quote-line__qty">
                <span class="tiny muted">العلب</span>
                <input class="input input--sm" type="number" name="quantity" min="1" max="${maxFor(line.item)}" step="1" value="${line.quantity}" aria-label="عدد العلب">
              </label>
              <span class="price nowrap" data-slot="line-total">${formatMoney(lineTotal(line), line.item.currency)}</span>
              ${iconButton("trash_2", "إزالة", { danger: true, data: { drop: index } })}
            </div>`,
          )}</div>`,
    );
    $$("[data-line]", box).forEach((row) => {
      const line = lines[Number(row.dataset.line)];
      const input = $("[name=quantity]", row);
      input.addEventListener("change", () => {
        const n = Math.trunc(Number(input.value));
        line.quantity = Number.isFinite(n) ? Math.max(1, Math.min(maxFor(line.item), n)) : 1;
        input.value = String(line.quantity);
        $("[data-slot=line-total]", row).textContent = formatMoney(lineTotal(line), line.item.currency);
        drawTotal();
      });
    });
    $$("[data-drop]", box).forEach((el) =>
      el.addEventListener("click", () => {
        lines.splice(Number(el.dataset.drop), 1);
        drawLines();
        search();
      }),
    );
    drawTotal();
  }

  function drawTotal() {
    const currency = lines[0]?.item.currency;
    $("[data-slot=total]", box).textContent = formatMoney(lines.reduce((sum, line) => sum + lineTotal(line), 0), currency);
    send.disabled = lines.length === 0;
  }

  function drawMissing() {
    render(
      $("[data-slot=missing]", box),
      missing.map(
        (name, index) => html`<span class="chip-removable"><bdi>${name}</bdi><button type="button" aria-label="إزالة ${name}" data-unmiss="${index}">${icon("x", 14)}</button></span>`,
      ),
    );
    $$("[data-unmiss]", box).forEach((el) =>
      el.addEventListener("click", () => {
        missing.splice(Number(el.dataset.unmiss), 1);
        drawMissing();
      }),
    );
  }

  function addMissing() {
    const name = missingInput.value.split(/\s+/).filter(Boolean).join(" ");
    if (name.length < 2) return;
    if (missing.some((m) => m.toLowerCase() === name.toLowerCase())) {
      missingInput.value = "";
      return;
    }
    if (missing.length >= 20) {
      toast.error("20 دواءً على الأكثر.");
      return;
    }
    missing = [...missing, name];
    missingInput.value = "";
    drawMissing();
  }
  $("[data-action=add-missing]", box).addEventListener("click", addMissing);
  missingInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addMissing();
    }
  });

  async function search() {
    const currentRequestNumber = ++requestNumber;
    const q = qInput.value.trim();
    const results = $("[data-slot=results]", box);
    if (q.length < 2) {
      render(results, "");
      return;
    }
    render(results, loading("نبحث في مخزونك…"));
    let found;
    try {
      found = await inventory.list({ q, limit: 8, with_alternatives: true });
    } catch (error) {
      if (currentRequestNumber === requestNumber) render(results, errorState(error));
      return;
    }
    if (currentRequestNumber !== requestNumber) return;
    const chosen = new Set(lines.map((line) => line.item.id));
    const groups = found.alternatives ?? [];
    const inResults = new Set(found.items.map((item) => item.medication_id));
    const all = [...found.items, ...groups.flatMap((group) => group.items)];
    const itemRow = (item, of = null) => {
      const reason = chosen.has(item.id) ? "مضاف" : !item.is_available ? "موقوف" : item.quantity < 1 ? "نفد" : "";
      return html`<div class="${of ? "row is-alt" : "row"}">
        <div class="grow">
          ${of ? alternativeOf(of) : ""}
          <div class="semi"><bdi>${item.medication.brand_name} ${item.medication.strength}</bdi></div>
          <div class="tiny muted">${dosageForm[item.medication.dosage_form] ?? item.medication.dosage_form} · ${formatMoney(item.unit_price, item.currency)} · عندك ${count(item.quantity, "box")}</div>
        </div>
        ${reason ? html`<span class="tiny muted">${reason}</span>` : button("إضافة", { size: "sm", variant: "soft", icon: "plus", data: { pick: item.id } })}
      </div>`;
    };
    const groupRows = (group) => group.items.map((item) => itemRow(item, group.medication));
    render(
      results,
      all.length === 0
        ? html`<p class="small muted">لا شيء بهذا الاسم في مخزونك، ولا بديل له. إن كان في الوصفة فاكتبه في «ليس عندي».</p>`
        : html`<div class="rows quote-results">
            ${found.items.map((item) => html`${itemRow(item)}${groups.filter((g) => g.medication.id === item.medication_id).map(groupRows)}`)}
            ${groups
              .filter((g) => !inResults.has(g.medication.id))
              .map(
                (g) => html`<div class="row"><p class="small soft">ليس عندك <bdi class="semi">${g.medication.brand_name} ${g.medication.strength}</bdi>، وعندك بديله:</p></div>${groupRows(g)}`,
              )}
          </div>`,
    );
    $$("[data-pick]", results).forEach((el) =>
      el.addEventListener("click", () => {
        const item = all.find((i) => i.id === el.dataset.pick);
        if (lines.length >= 20) {
          toast.error("20 دواءً على الأكثر في الطلب.");
          return;
        }
        lines = [...lines, { item, quantity: 1 }];
        drawLines();
        qInput.value = "";
        render(results, "");
        qInput.focus();
      }),
    );
  }
  qInput.addEventListener("input", debounce(search, 300));

  send.addEventListener("click", async () => {
    setBusy(send, true);
    let updated;
    try {
      updated = await orders.quote(order.id, {
        items: lines.map((line) => ({ medication_id: line.item.medication_id, quantity: line.quantity })),
        ...(missing.length ? { missing } : {}),
      });
    } catch (error) {
      setBusy(send, false);
      send.disabled = lines.length === 0;
      setAlert(errorBox, "error", errorMessage(error));
      return;
    }
    toast.success("أُرسل العرض للمريض. يصلك إشعار حين يوافق.");
    onQuoted?.(updated);
  });

  drawLines();
  drawMissing();
}
