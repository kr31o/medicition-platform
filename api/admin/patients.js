import { api, apiPage } from "../shared/client.js";

const ROOT = "/api/v1/auth/admin/patients";

export const accounts = {
  patients: (query) => apiPage(ROOT, query),
  patientsSummary: () => api(`${ROOT}/summary`),
  suspendPatient: (userId, reason) =>
    api(`${ROOT}/${userId}/suspend`, { method: "POST", body: { reason } }),
  reactivatePatient: (userId) => api(`${ROOT}/${userId}/reactivate`, { method: "POST" }),
};
