import apiClient from '../lib/apiClient';

const BASE = '/site-lifecycle/v1/releases';
const path = (id) => `${BASE}/${encodeURIComponent(id)}`;
const unwrap = (response) => response.data?.data ?? response.data;

export const lifecycleReleaseAPI = {
  history: async ({ signal } = {}) => unwrap(await apiClient.get(`${BASE}/history`, { signal })),
  review: async (id, { signal } = {}) => unwrap(await apiClient.get(path(id), { signal })),
  approve: async (id, body) => unwrap(await apiClient.post(`${path(id)}/approve`, body)),
  activate: async (id, body) => unwrap(await apiClient.post(`${path(id)}/activate`, body)),
  revoke: async (id, body) =>
    unwrap(await apiClient.post(`${BASE}/approvals/${encodeURIComponent(id)}/revoke`, body)),
};
