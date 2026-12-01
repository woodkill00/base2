import { siteManifest } from '../config/siteRuntime';
import apiClient from '../lib/apiClient';

function path(siteId) {
  if (!siteId || siteId !== siteManifest.siteId) throw new Error('seo_site_unavailable');
  return `/owner/v1/sites/${encodeURIComponent(siteId)}/seo-draft`;
}

export const siteOwnerSeoAPI = {
  async loadDraft({ siteId, signal }) {
    const { data } = await apiClient.get(path(siteId), { signal });
    return data;
  },
  async saveDraft({ siteId, expectedVersion, change, signal }) {
    const { data } = await apiClient.patch(path(siteId), { siteId, expectedVersion, change }, { signal });
    return data;
  },
};
