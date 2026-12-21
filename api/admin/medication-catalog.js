import { api, apiPage } from "../shared/client.js";

const ROOT = "/api/v1/admin/medications";

export const adminMedications = {
  adminSummary: () => api(`${ROOT}/summary`),
  create: (body) => api(ROOT, { method: "POST", body }),
  update: (medicationId, body) => api(`${ROOT}/${medicationId}`, { method: "PATCH", body }),
  stockMove: (medicationId, body) =>
    api(`${ROOT}/${medicationId}/stock-movements`, { method: "POST", body }),
  stockMovements: (medicationId, query = {}) =>
    apiPage(`${ROOT}/${medicationId}/stock-movements`, query),
};
