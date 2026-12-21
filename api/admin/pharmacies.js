import { api, apiPage, apiDownload } from "../shared/client.js";

const ROOT = "/api/v1/admin/pharmacies";

export const pharmacies = {
  adminList: (query) => apiPage(ROOT, query),
  adminSummary: () => api(`${ROOT}/summary`),
  adminGet: (pharmacyId) => api(`${ROOT}/${pharmacyId}`),
  adminAction: (pharmacyId, action, reason, reviewToken) => {
    const body = {};
    if (reason) body.reason = reason;
    if (action === "approve" && reviewToken) body.review_token = reviewToken;
    return api(`${ROOT}/${pharmacyId}/${action}`, { method: "POST", body });
  },
  adminDownload: (pharmacyId, documentId) =>
    apiDownload(`${ROOT}/${pharmacyId}/documents/${documentId}/file`),
};
