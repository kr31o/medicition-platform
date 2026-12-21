import { pharmacies } from "/api/pharmacy/profile.js";
import { html, render } from "../../shared/dom-helpers.js";
import { onPlaceCentre } from "../../shared/syrian-cities.js";
import { pharmacyStatus } from "../../shared/arabic-labels.js";
import { alertBox, button, emptyState, errorState, loading } from "../../shared/ui-components.js";

export function pointOf(data) {
  const lat = Number(data.latitude);
  const lng = Number(data.longitude);
  return data.latitude !== "" && data.longitude !== "" && data.latitude != null && Number.isFinite(lat) && Number.isFinite(lng) ? [lat, lng] : null;
}

export function hasOwnPoint(data) {
  const point = pointOf(data);
  return Boolean(point) && !onPlaceCentre(data.city, point[0], point[1]);
}

export async function activePharmacy(container, known = undefined) {
  let pharmacy = known;
  if (pharmacy === undefined) {
    render(container, loading());
    try {
      pharmacy = await pharmacies.me();
    } catch (error) {
      render(container, errorState(error, { retry: true }));
      container.querySelector("[data-action=retry]").addEventListener("click", () => location.reload());
      return null;
    }
  }
  if (!pharmacy) {
    render(
      container,
      html`<div class="card">${emptyState({
        icon: "store",
        title: "أنشئ ملف صيدليتك أولًا",
        hint: "بعد إنشاء الملف ورفع الرخصة يراجعه مدير النظام.",
        action: button("إنشاء الملف", { variant: "primary", href: "/pharmacy/profile" }),
      })}</div>`,
    );
    return null;
  }
  if (pharmacy.status !== "ACTIVE") {
    render(
      container,
      alertBox(pharmacy.status === "PENDING_APPROVAL" ? "info" : "warning", `صيدليتك ${pharmacyStatus[pharmacy.status]}. الطلبات والمخزون متاحة بعد الاعتماد.`, {
        action: button("ملف الصيدلية", { size: "sm", href: "/pharmacy/profile" }),
      }),
    );
    return null;
  }
  render(container, "");
  container.hidden = true;
  return pharmacy;
}
