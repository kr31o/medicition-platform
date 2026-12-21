import { api } from "./client.js";

const ROOT = "/api/v1/auth";

export const auth = {
  register: (body) => api(`${ROOT}/register`, { method: "POST", body, auth: false }),
  login: (identifier, password) =>
    api(`${ROOT}/login`, { method: "POST", body: { identifier, password }, auth: false }),
  logout: (refreshToken) =>
    api(`${ROOT}/logout`, { method: "POST", body: { refresh_token: refreshToken }, auth: false }),
};
