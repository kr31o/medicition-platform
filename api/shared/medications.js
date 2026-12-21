import { api, apiPage } from "./client.js";

const ROOT = "/api/v1/medications";

export const medications = {
  search: (query) => apiPage(ROOT, query),
  categories: () => api(`${ROOT}/categories`),
  get: (medicationId) => api(`${ROOT}/${medicationId}`),
  alternatives: (medicationId) => api(`${ROOT}/${medicationId}/alternatives`),
};
