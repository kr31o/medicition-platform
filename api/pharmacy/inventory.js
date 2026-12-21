import { api, apiPage } from "../shared/client.js";

const ROOT = "/api/v1/inventory";

export const inventory = {
  list: (query) => apiPage(ROOT, query),
  bulkCreate: (items) => api(`${ROOT}/bulk`, { method: "POST", body: { items } }),
  update: (itemId, body) => api(`${ROOT}/${itemId}`, { method: "PATCH", body }),
  move: (itemId, body) => api(`${ROOT}/${itemId}/movements`, { method: "POST", body }),
  movements: (itemId, query = {}) => apiPage(`${ROOT}/${itemId}/movements`, query),
};
