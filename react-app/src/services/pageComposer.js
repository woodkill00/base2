import apiClient from '../lib/apiClient';

const base = (pageId) => `/content/v1/composer/pages/${encodeURIComponent(pageId)}`;
const unwrap = (response) => response?.data?.data ?? response?.data;

export const pageComposerAPI = {
  read: async (pageId, { signal } = {}) => unwrap(await apiClient.get(base(pageId), { signal })),
  save: async (pageId, draft, { signal } = {}) =>
    unwrap(await apiClient.put(base(pageId), draft, { signal })),
};
