import { api, apiIfExists } from "../shared/client.js";

const ROOT = "/api/v1/patients/me";

export const patients = {
  me: () => apiIfExists(ROOT),
  create: (body) => api(ROOT, { method: "POST", body }),
  update: (body) => api(ROOT, { method: "PATCH", body }),
};
