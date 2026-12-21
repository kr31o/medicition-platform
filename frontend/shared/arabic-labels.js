export { errorMessage, fieldErrors } from "./arabic-errors.js";

export const orderStatus = {
  IN_REVIEW: "بانتظار مراجعة الوصفة",
  QUOTED: "بانتظار موافقة المريض",
  PENDING: "بانتظار الصيدلية",
  DISPENSED: "تم الصرف",
  REJECTED: "مرفوض",
  CANCELLED: "ملغى",
};

export const orderStatusTone = {
  IN_REVIEW: "blue",
  QUOTED: "violet",
  PENDING: "amber",
  DISPENSED: "green",
  REJECTED: "coral",
  CANCELLED: "neutral",
};

export const orderAction = {
  quote: "إرسال العرض للمريض",
  approve: "موافقة على العرض",
  dispense: "قبول وصرف",
  reject: "رفض",
  cancel: "إلغاء الطلب",
};

export const accountStatus = {
  ACTIVE: "نشط",
  SUSPENDED: "موقوف",
  DEACTIVATED: "معطَّل",
};

export const accountStatusTone = {
  ACTIVE: "green",
  SUSPENDED: "coral",
  DEACTIVATED: "neutral",
};

export const pharmacyStatus = {
  PENDING_APPROVAL: "بانتظار الاعتماد",
  ACTIVE: "معتمدة",
  REJECTED: "مرفوضة",
  SUSPENDED: "موقوفة",
};

export const pharmacyStatusTone = {
  PENDING_APPROVAL: "amber",
  ACTIVE: "green",
  REJECTED: "coral",
  SUSPENDED: "neutral",
};

export const dosageForm = {
  TABLET: "أقراص",
  CAPSULE: "كبسولات",
  SYRUP: "شراب",
  SUSPENSION: "معلّق",
  INJECTION: "حقن",
  CREAM: "كريم",
  OINTMENT: "مرهم",
  GEL: "جل",
  DROPS: "قطرات",
  INHALER: "بخاخ",
  SUPPOSITORY: "تحاميل",
  PATCH: "لصقات",
  SACHET: "أكياس",
  OTHER: "أخرى",
};

export const medicationCategory = {
  ANALGESIC: "مسكنات وخافضات حرارة",
  ANTIBIOTIC: "مضادات حيوية",
  CARDIOVASCULAR: "القلب والضغط",
  DIABETES: "السكري",
  RESPIRATORY: "الجهاز التنفسي",
  GASTROINTESTINAL: "الجهاز الهضمي",
  ALLERGY: "الحساسية",
  VITAMINS: "فيتامينات ومكملات",
  DERMATOLOGY: "الجلدية",
  NEUROLOGY: "الأعصاب والصحة النفسية",
  HORMONAL: "الهرمونات والغدد",
  EYE_ENT: "العين والأنف والأذن",
  MUSCULOSKELETAL: "العظام والمفاصل",
  OTHER: "أخرى",
};

export const packUnit = {
  TABLET: "قرص",
  CAPSULE: "كبسولة",
  ML: "مل",
  G: "غرام",
  DOSE: "بخّة",
  PIECE: "قطعة",
};

export const documentType = {
  PHARMACY_LICENSE: "رخصة الصيدلية",
  COMMERCIAL_REGISTRATION: "السجل التجاري",
  PHARMACIST_LICENSE: "رخصة مزاولة صيدلي",
  OTHER: "أخرى",
};

export const movementType = {
  INITIAL: "رصيد افتتاحي",
  RESTOCK: "توريد",
  ADJUSTMENT: "تسوية",
  DISPENSE: "صرف طلب",
  DISPENSE_REVERSAL: "تراجع عن صرف",
};

export const adminMovementType = {
  RESTOCK: "زيادة",
  WITHDRAWAL: "نقص",
  COUNT: "جرد",
  SUPPLY: "أخذته صيدلية",
  SUPPLY_RETURN: "رجع للمخزون",
};

export const doseState = {
  UPCOMING: "قادمة",
  DUE: "حان وقتها",
  OVERDUE: "متأخرة",
  TAKEN: "أُخذت",
  MISSED: "فاتت",
  SKIPPED: "تُركت",
};

export const doseStateTone = {
  UPCOMING: "neutral",
  DUE: "blue",
  OVERDUE: "amber",
  TAKEN: "green",
  MISSED: "coral",
  SKIPPED: "neutral",
};

export const roleLabel = {
  PATIENT: "مريض",
  PHARMACY: "صيدلية",
  ADMIN: "مدير النظام",
  SYSTEM: "النظام",
};

export const weekdays = [
  { value: 6, label: "السبت" },
  { value: 7, label: "الأحد" },
  { value: 1, label: "الاثنين" },
  { value: 2, label: "الثلاثاء" },
  { value: 3, label: "الأربعاء" },
  { value: 4, label: "الخميس" },
  { value: 5, label: "الجمعة" },
];

export const E164 = /^\+[1-9][0-9]{7,14}$/;
const PHONE_HINT = "اكتب رقم الهاتف بالصيغة الدولية، مثل \u200e+963944000000";

export function identifierHint(value) {
  const v = value.trim();
  if (!v || v.includes("@")) return "";
  return E164.test(v) ? "" : PHONE_HINT;
}
