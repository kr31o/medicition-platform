import { medicationRequests } from "/api/admin/medication-requests.js";
import { adminMedications } from "/api/admin/medication-catalog.js";
import { $, html } from "../../shared/dom-helpers.js";
import { CATEGORY_OPTIONS } from "../../shared/medication-picker.js";
import { dosageForm, errorMessage, fieldErrors, packUnit } from "../../shared/arabic-labels.js";
import {
  button, field, openModal, selectField, setAlert, setBusy, showFieldErrors, toast,
} from "../../shared/ui-components.js";

const FIELDS = ["brand_name", "generic_name", "strength", "dosage_form", "category", "manufacturer", "pack_size", "pack_unit", "description", "low_stock_threshold"];
const OPTIONAL = ["manufacturer", "description"];
const NUMBERS = ["stock_quantity", "low_stock_threshold"];
const REQUIRED = ["brand_name", "generic_name", "strength", "pack_size", "category", "low_stock_threshold"];
const FORM_OPTIONS = Object.entries(dosageForm).map(([value, label]) => ({ value, label }));
const UNIT_OPTIONS = Object.entries(packUnit).map(([value, label]) => ({ value, label }));

function saveMedication(values, medication) {
  for (const key of NUMBERS) {
    if (key in values) values[key] = Number(values[key]);
  }
  if (!medication) {
    for (const key of OPTIONAL) {
      if (!values[key].trim()) delete values[key];
    }
    return adminMedications.create(values);
  }

  const changes = {};
  for (const key of FIELDS) {
    if (String(values[key]) === String(medication[key] ?? "")) continue;
    changes[key] = OPTIONAL.includes(key) && !values[key].trim() ? null : values[key];
  }
  if (!Object.keys(changes).length) return medication;
  return adminMedications.update(medication.id, changes);
}

export function openMedicationEditor({ medication = null, prefill = {}, request = null, onSaved }) {
  const value = (key, fallback = "") => String(medication?.[key] ?? prefill[key] ?? fallback);
  const modal = openModal({
    title: medication ? "تعديل دواء" : "دواء جديد",
    body: html`<div class="stack">
      <div data-slot="error" hidden></div>
      <div class="grid grid--2">
        ${field("الاسم التجاري", "brand_name", { value: value("brand_name"), dir: "ltr" })}
        ${field("المادة الفعالة", "generic_name", { value: value("generic_name"), dir: "ltr", placeholder: "Paracetamol + Caffeine", hint: "عدة مواد: افصل بينها بـ +" })}
        ${field("التركيز", "strength", { value: value("strength"), placeholder: "500 mg / 65 mg", dir: "ltr", hint: "كمية كل مادة بترتيب المواد نفسه" })}
        ${selectField("الشكل الدوائي", "dosage_form", FORM_OPTIONS, { value: value("dosage_form", "TABLET") })}
        ${field("عدد الوحدات في العلبة", "pack_size", { type: "number", value: value("pack_size"), min: 0.01, step: "any" })}
        ${selectField("وحدة العد", "pack_unit", UNIT_OPTIONS, { value: value("pack_unit", "TABLET") })}
      </div>
      ${selectField("التصنيف", "category", [{ value: "", label: "اختر التصنيف" }, ...CATEGORY_OPTIONS], {
        value: value("category"),
        required: true,
      })}
      ${field("الشركة المصنّعة", "manufacturer", { value: value("manufacturer"), placeholder: "مثل: يونيفارما", hint: "اختياري" })}
      ${field("وصف مختصر (الفئة الدوائية)", "description", { value: value("description"), multiline: true })}
      <div class="grid grid--2">
        ${medication
          ? html`<div class="field"><span class="field__label">مخزون الإدارة</span><div class="strong num" style="padding-block: 8px">${Number(medication.stock_quantity).toLocaleString("en-US")} علبة</div><span class="field__hint">يتغير من «المخزون»</span></div>`
          : field("الكمية الأولى (علب)", "stock_quantity", { type: "number", value: "5000", min: 0, step: 1 })}
        ${field("حد التنبيه (علب)", "low_stock_threshold", { type: "number", value: value("low_stock_threshold", "500"), min: 0, step: 1, hint: "يصلك إشعار حين ينزل المخزون إليه" })}
      </div>
    </div>`,
    footer: html`${button("إلغاء", { variant: "quiet", action: "cancel" })}${button(medication ? "حفظ" : "إضافة الدواء", { variant: "primary", action: "save" })}`,
  });
  const root = modal.root;
  const save = $("[data-action=save]", root);
  const keys = medication ? FIELDS : [...FIELDS, "stock_quantity"];
  const readForm = () => Object.fromEntries(keys.map((key) => [key, $(`[name=${key}]`, root).value]));
  function validateMedication() {
    const values = readForm();
    save.disabled = REQUIRED.some((key) => !values[key].trim()) || values.stock_quantity === "";
  }
  root.addEventListener("input", validateMedication);
  root.addEventListener("change", validateMedication);
  $("[data-action=cancel]", root).addEventListener("click", modal.close);
  validateMedication();

  save.addEventListener("click", async () => {
    setBusy(save, true);
    let saved;
    try {
      saved = await saveMedication(readForm(), medication);
    } catch (error) {
      setBusy(save, false);
      validateMedication();
      setAlert($("[data-slot=error]", root), "error", errorMessage(error));
      showFieldErrors(root, fieldErrors(error));
      return;
    }
    modal.close();
    if (request) {
      try {
        await medicationRequests.resolve(request, `أُضيف الدواء إلى القائمة: ${saved.brand_name} ${saved.strength}`);
        toast.success("أُضيف الدواء، وأُبلغ صاحب الطلب");
      } catch (error) {
        toast.success("أُضيف الدواء");
        toast.error(error);
      }
    } else {
      toast.success(medication ? "حُفظ الدواء" : "أُضيف الدواء");
    }
    onSaved();
  });
}
