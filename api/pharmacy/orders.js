import { api, apiPage, apiBlob } from "../shared/client.js";

const ROOT = "/api/v1/pharmacy/orders";

export const orders = {
  queue: (query) => apiPage(ROOT, query),
  queueSummary: () => api(`${ROOT}/summary`),
  pharmacyGet: (orderId) => api(`${ROOT}/${orderId}`),
  pharmacyPrescription: (orderId) => apiBlob(`${ROOT}/${orderId}/prescription`),
  quote: (orderId, body) => api(`${ROOT}/${orderId}/quote`, { method: "POST", body }),
  setDosePlan: (orderId, itemId, plan) => {
    const path = `${ROOT}/${orderId}/items/${itemId}/dose-plan`;
    return api(path, plan ? { method: "PUT", body: plan } : { method: "DELETE" });
  },
  pharmacyAction: (orderId, action, reason) =>
    api(`${ROOT}/${orderId}/${action}`, { method: "POST", body: reason ? { reason } : undefined }),
  dispense: (orderId, dosePlans) => {
    const hasPlans = dosePlans && Object.keys(dosePlans).length > 0;
    return api(`${ROOT}/${orderId}/dispense`, {
      method: "POST",
      body: hasPlans ? { dose_plans: dosePlans } : undefined,
    });
  },
};
