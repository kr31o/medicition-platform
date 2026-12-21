import { api, apiIfExists, apiDownload } from "../shared/client.js";

const ROOT = "/api/v1/pharmacies/me";

export const pharmacies = {
  me: () => apiIfExists(ROOT),
  create: (body) => api(ROOT, { method: "POST", body }),
  update: (body) => api(ROOT, { method: "PATCH", body }),
  resubmit: () => api(`${ROOT}/resubmit`, { method: "POST" }),
  history: () => api(`${ROOT}/history`),
  documents: () => api(`${ROOT}/documents`),
  upload: (documentType, file) => {
    const form = new FormData();
    form.append("document_type", documentType);
    form.append("file", file);
    return api(`${ROOT}/documents`, { method: "POST", form });
  },
  download: (documentId) => apiDownload(`${ROOT}/documents/${documentId}/file`),
  deleteDocument: (documentId) => api(`${ROOT}/documents/${documentId}`, { method: "DELETE" }),
  pharmacists: () => api(`${ROOT}/pharmacists`, { query: { include_inactive: true } }),
  addPharmacist: (body) => api(`${ROOT}/pharmacists`, { method: "POST", body }),
  updatePharmacist: (pharmacistId, body) =>
    api(`${ROOT}/pharmacists/${pharmacistId}`, { method: "PATCH", body }),
};
