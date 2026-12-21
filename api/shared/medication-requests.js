import { api, apiPage } from "./client.js";

const ROOT = "/api/v1/medication-requests";

export const medicationRequests = {
  mine: (query) => apiPage(ROOT, query),
  create: (body) => api(ROOT, { method: "POST", body }),
};
