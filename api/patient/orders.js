import { api, apiPage, apiBlob } from "../shared/client.js";

const ROOT = "/api/v1/orders";

export const orders = {
  place: (body, idempotencyKey) =>
    api(ROOT, { method: "POST", body, headers: { "Idempotency-Key": idempotencyKey } }),
  sendPrescription: (pharmacyId, file, note, idempotencyKey) => {
    const form = new FormData();
    form.append("pharmacy_id", pharmacyId);
    if (note) form.append("note", note);
    form.append("file", file);
    return api(`${ROOT}/prescriptions`, {
      method: "POST",
      form,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  mine: (query) => apiPage(ROOT, query),
  get: (orderId) => api(`${ROOT}/${orderId}`),
  prescription: (orderId) => apiBlob(`${ROOT}/${orderId}/prescription`),
  approve: (orderId) => api(`${ROOT}/${orderId}/approve`, { method: "POST" }),
  cancel: (orderId, reason) =>
    api(`${ROOT}/${orderId}/cancel`, { method: "POST", body: reason ? { reason } : {} }),
};
