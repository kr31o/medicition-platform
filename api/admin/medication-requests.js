import { api, apiPage } from "../shared/client.js";

const ROOT = "/api/v1/admin/medication-requests";

export const medicationRequests = {
  all: (query) => apiPage(ROOT, query),
  summary: () => api(`${ROOT}/summary`),
  resolve: (requestId, reply) =>
    api(`${ROOT}/${requestId}/resolve`, { method: "POST", body: reply ? { reply } : {} }),
  reject: (requestId, reply) => api(`${ROOT}/${requestId}/reject`, { method: "POST", body: { reply } }),
};
