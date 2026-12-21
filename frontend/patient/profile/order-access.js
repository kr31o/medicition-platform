import { patients } from "/api/patient/profile.js";
import { $, render } from "../../shared/dom-helpers.js";
import { alertBox, button, errorState } from "../../shared/ui-components.js";

export async function checkOrderAccess() {
  const box = $("#profile-alert");
  try {
    const hasProfile = Boolean(await patients.me());
    box.hidden = hasProfile;
    if (!hasProfile) {
      const action = button("إكمال الملف", { size: "sm", href: "/patient/profile" });
      render(box, alertBox("warning", "أكمل ملفك الشخصي قبل إرسال أي طلب.", { action }));
    }
    return hasProfile;
  } catch (error) {
    box.hidden = false;
    render(box, errorState(error, { retry: true }));
    $("[data-action=retry]", box).addEventListener("click", () => location.reload());
    return false;
  }
}
