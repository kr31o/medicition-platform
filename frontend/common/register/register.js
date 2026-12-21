import { auth } from "/api/shared/auth.js";
import { session } from "/api/shared/client.js";
import { $ } from "../../shared/dom-helpers.js";
import { homeFor, startAuthPage } from "../../shared/page-layout.js";
import { E164, errorMessage } from "../../shared/arabic-labels.js";
import { setAlert, setBusy, showFieldErrors, toast, wireSegmented } from "../../shared/ui-components.js";

await startAuthPage();

const FIRST_PAGE = { PATIENT: "/patient/profile", PHARMACY: "/pharmacy/profile" };
const PHONE_FORMAT = "بالصيغة الدولية، مثل ‎+963944000000";

const form = $("#form");
const identifier = $("#identifier");
const password = $("#password");
const confirmPassword = $("#confirm");
const submit = $("button[type=submit]", form);
let accountType = "PATIENT";
let channel = "email";

function validateRegistration() {
  const phoneInvalid = channel === "phone" && identifier.value.length > 0 && !E164.test(identifier.value.trim());
  const mismatch = confirmPassword.value.length > 0 && confirmPassword.value !== password.value;
  showFieldErrors(form, {
    identifier: phoneInvalid ? PHONE_FORMAT : undefined,
    confirm: mismatch ? "كلمتا المرور غير متطابقتين" : undefined,
  });
  submit.disabled = !identifier.value || password.value.length < 8 || password.value !== confirmPassword.value || phoneInvalid;
}

wireSegmented($("#account-type"), (value) => (accountType = value));
wireSegmented($("#channel"), (value) => {
  channel = value;
  const email = value === "email";
  $("#identifier-label").textContent = email ? "البريد الإلكتروني" : "رقم الهاتف";
  identifier.type = email ? "email" : "tel";
  identifier.placeholder = email ? "name@example.com" : "+963944000000";
  identifier.autocomplete = email ? "email" : "tel";
  identifier.value = "";
  $("#identifier-hint").dataset.hint = email ? "" : PHONE_FORMAT;
  validateRegistration();
  identifier.focus();
});
[identifier, password, confirmPassword].forEach((input) => input.addEventListener("input", validateRegistration));
validateRegistration();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  setBusy(submit, true);
  setAlert($("#error"), "error", "");
  const value = identifier.value.trim();
  try {
    await auth.register({ account_type: accountType, [channel]: value, password: password.value });
  } catch (error) {
    setBusy(submit, false);
    validateRegistration();
    setAlert($("#error"), "error", errorMessage(error));
    return;
  }
  try {
    const tokens = await auth.login(value, password.value);
    session.set(tokens.access_token, tokens.refresh_token);
    const role = session.principal().role;
    toast.later(accountType === "PHARMACY" ? "أُنشئ حسابك. أدخل بيانات صيدليتك الآن." : "أُنشئ حسابك. أكمل ملفك الشخصي لتبدأ.");
    location.replace(FIRST_PAGE[role] ?? homeFor(role));
  } catch {
    toast.later("أُنشئ حسابك. سجّل الدخول الآن.");
    location.replace("/login");
  }
});
