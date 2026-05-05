import { API_BASE } from "./common_api";


export const api = {
  history: (params) =>
    fetch(`${API_BASE}/timesheet/history?${params}`),

  submit: (formData) =>
    fetch(`${API_BASE}/timesheet/submit`, {
      method: "POST",
      body: formData,
    }),

  update: (formData) =>
    fetch(`${API_BASE}/timesheet/update`, {
      method: "PATCH",
      body: formData,
    }),

  delete: (empID, date) =>
    fetch(`${API_BASE}/timesheet/delete?empID=${empID}&date=${date}`, {
      method: "DELETE",
    }),

  myTasks: (empID) =>
    fetch(`${API_BASE}/timesheet/my_tasks?empID=${empID}`),

  assignableEmployees: (email) =>
    fetch(`${API_BASE}/dashboard/assignable_employees?email=${email}`),

  assignTask: (formData) =>
    fetch(`${API_BASE}/timesheet/assign_task`, {
      method: "POST",
      body: formData,
    }),

  downloadMonthly: (email, empID, month) =>
    fetch(
      `${API_BASE}/timesheet/download_monthly?email=${encodeURIComponent(
        email
      )}&empID=${encodeURIComponent(empID)}&month=${encodeURIComponent(month)}`
    ),
};
