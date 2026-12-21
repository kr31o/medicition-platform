import { api, apiPage } from "../shared/client.js";

const ROOT = "/api/v1/health";

export const health = {
  medications: () => api(`${ROOT}/medications`),
  medication: (patientMedicationId) => api(`${ROOT}/medications/${patientMedicationId}`),
  updateMedication: (patientMedicationId, body) =>
    api(`${ROOT}/medications/${patientMedicationId}`, { method: "PATCH", body }),
  createSchedule: (patientMedicationId, body) =>
    api(`${ROOT}/medications/${patientMedicationId}/schedules`, { method: "POST", body }),
  updateSchedule: (scheduleId, body) => api(`${ROOT}/schedules/${scheduleId}`, { method: "PATCH", body }),
  day: (date) => api(`${ROOT}/doses`, { query: { date } }),
  record: (body) => api(`${ROOT}/doses`, { method: "POST", body }),
  history: (query) => apiPage(`${ROOT}/doses/history`, query),
};
