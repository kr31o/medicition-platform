import { api, apiPage } from "./client.js";

const ROOT = "/api/v1/notifications";

export const notifications = {
  list: (query) => apiPage(ROOT, query),
  unreadCount: () => api(`${ROOT}/unread-count`),
  markRead: (notificationId) => api(`${ROOT}/${notificationId}/read`, { method: "POST" }),
  markAllRead: () => api(`${ROOT}/read-all`, { method: "POST" }),
};
