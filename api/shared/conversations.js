import { api, apiPage } from "./client.js";

const ROOT = "/api/v1/conversations";

export const conversations = {
  list: (query) => apiPage(ROOT, query),
  unreadCount: () => api(`${ROOT}/unread-count`),
  withPharmacy: (pharmacyId) => api(ROOT, { method: "POST", body: { pharmacy_id: pharmacyId } }),
  forOrder: (orderId) => api(`${ROOT}/for-order/${orderId}`, { method: "POST" }),
  thread: (conversationId, query) => api(`${ROOT}/${conversationId}`, { query }),
  send: (conversationId, message) =>
    api(`${ROOT}/${conversationId}/messages`, { method: "POST", body: { body: message } }),
  markRead: (conversationId) => api(`${ROOT}/${conversationId}/read`, { method: "POST" }),
};
