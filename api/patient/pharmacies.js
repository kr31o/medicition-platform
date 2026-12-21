import { api, apiPage } from "../shared/client.js";

const ROOT = "/api/v1/pharmacies";

export const pharmacies = {
  nearby: (query) => api(`${ROOT}/nearby`, { query }),
  nearbyAlternatives: (query) => api(`${ROOT}/nearby/alternatives`, { query }),
  directory: (query) => apiPage(ROOT, query),
  get: (pharmacyId) => api(`${ROOT}/${pharmacyId}`),
  offers: (pharmacyId, query) => api(`${ROOT}/${pharmacyId}/medications`, { query }),
};
