import { siteManifest } from '../config/siteRuntime';
import apiClient from '../lib/apiClient';

const root = '/leads/v1';
const leadPath = (id) => `${root}/${encodeURIComponent(id)}`;

function scoped(scope) {
  // The existing API client binds auth/CSRF and the generated runtime site header.
  // This layer will not let a component's stale site select another site's data.
  if (!scope || scope.siteId !== siteManifest.siteId || !scope.actorId) {
    throw new Error('lead_scope_unavailable');
  }
}

export const leadInboxAPI = {
  async list(scope, { status, assignment, assigneeId, cursor }, { signal } = {}) {
    scoped(scope);
    const { data } = await apiClient.get(root, {
      signal,
      params: {
        limit: 25,
        ...(status ? { status } : {}),
        assignment,
        ...(assignment === 'member' ? { assigneeId } : {}),
        ...(cursor ? { cursor } : {}),
      },
    });
    return data;
  },
  async assignees(scope, { signal, prefix } = {}) {
    scoped(scope);
    const { data } = await apiClient.get(`${root}/assignees`, {
      signal,
      params: prefix ? { prefix } : {},
    });
    return data;
  },
  async detail(scope, id, { signal } = {}) {
    scoped(scope);
    const { data } = await apiClient.get(leadPath(id), { signal });
    return data;
  },
  async patch(scope, id, action, { signal } = {}) {
    scoped(scope);
    const { data } = await apiClient.patch(leadPath(id), action, { signal });
    return data;
  },
};
