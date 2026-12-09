import { beforeEach, expect, test, vi } from 'vitest';

import { siteManifest } from '../config/siteRuntime';
import apiClient from '../lib/apiClient';
import { leadInboxAPI } from '../services/leadInbox';
import { lifecycleReleaseAPI } from '../services/lifecycleRelease';
import { pageComposerAPI } from '../services/pageComposer';
import { siteOwnerSeoAPI } from '../services/siteOwnerSeo';

vi.mock('../lib/apiClient', () => ({
  default: { get: vi.fn(), patch: vi.fn(), post: vi.fn(), put: vi.fn() },
}));

const scope = { siteId: siteManifest.siteId, actorId: 'synthetic-owner' };

beforeEach(() => vi.resetAllMocks());

test('lead list passes a bounded page, owner-selected filter, cursor and cancel signal', async () => {
  const signal = new AbortController().signal;
  apiClient.get.mockResolvedValue({ data: ['synthetic-lead'] });
  await expect(leadInboxAPI.list(scope, {
    status: 'in_progress', assignment: 'member', assigneeId: 'member-1', cursor: 'opaque-next',
  }, { signal })).resolves.toEqual(['synthetic-lead']);
  expect(apiClient.get).toHaveBeenLastCalledWith('/leads/v1', {
    signal,
    params: {
      limit: 25, status: 'in_progress', assignment: 'member', assigneeId: 'member-1',
      cursor: 'opaque-next',
    },
  });

  await leadInboxAPI.list(scope, { assignment: 'unassigned', assigneeId: 'must-not-leak' });
  expect(apiClient.get).toHaveBeenLastCalledWith('/leads/v1', {
    signal: undefined, params: { limit: 25, assignment: 'unassigned' },
  });
});

test('lead read/patch scopes encoded paths and never contacts an unbound or different site', async () => {
  const change = { expectedRevision: 2, note: 'synthetic' };
  for (const bad of [null, { ...scope, siteId: 'other-site' }, { ...scope, actorId: '' }]) {
    await expect(leadInboxAPI.detail(bad, 'lead-1')).rejects.toThrow('lead_scope_unavailable');
    await expect(leadInboxAPI.patch(bad, 'lead-1', change)).rejects.toThrow('lead_scope_unavailable');
  }
  expect(apiClient.get).not.toHaveBeenCalled();
  expect(apiClient.patch).not.toHaveBeenCalled();

  apiClient.get.mockResolvedValue({ data: { revision: 2 } });
  apiClient.patch.mockResolvedValue({ data: { revision: 3 } });
  const signal = new AbortController().signal;
  await leadInboxAPI.assignees(scope);
  expect(apiClient.get).toHaveBeenLastCalledWith('/leads/v1/assignees', {
    signal: undefined, params: {},
  });
  await leadInboxAPI.assignees(scope, { prefix: 'mem', signal });
  expect(apiClient.get).toHaveBeenLastCalledWith('/leads/v1/assignees', {
    signal, params: { prefix: 'mem' },
  });
  await expect(leadInboxAPI.detail(scope, 'lead/1', { signal })).resolves.toEqual({ revision: 2 });
  expect(apiClient.get).toHaveBeenLastCalledWith('/leads/v1/lead%2F1', { signal });
  await expect(leadInboxAPI.patch(scope, 'lead/1', change, { signal })).resolves.toEqual({
    revision: 3,
  });
  expect(apiClient.patch).toHaveBeenLastCalledWith('/leads/v1/lead%2F1', change, { signal });
});

test('SEO sends expected version only to the compiled site and preserves backend conflicts', async () => {
  const signal = new AbortController().signal;
  const siteId = scope.siteId;
  const change = { type: 'removeRedirect', sourcePath: '/previous' };
  await expect(siteOwnerSeoAPI.loadDraft({ siteId: 'other' })).rejects.toThrow('seo_site_unavailable');
  await expect(siteOwnerSeoAPI.saveDraft({ expectedVersion: 'old', change }))
    .rejects.toThrow('seo_site_unavailable');
  expect(apiClient.get).not.toHaveBeenCalled();
  expect(apiClient.patch).not.toHaveBeenCalled();
  apiClient.get.mockResolvedValue({ data: { version: 'valid' } });
  const path = `/owner/v1/sites/${encodeURIComponent(siteId)}/seo-draft`;
  await expect(siteOwnerSeoAPI.loadDraft({ siteId, signal })).resolves.toEqual({ version: 'valid' });
  expect(apiClient.get).toHaveBeenCalledWith(path, { signal });
  apiClient.patch.mockResolvedValueOnce({ data: { version: 'next' } });
  await expect(siteOwnerSeoAPI.saveDraft({ siteId, signal, expectedVersion: 'valid', change }))
    .resolves.toEqual({ version: 'next' });
  expect(apiClient.patch).toHaveBeenLastCalledWith(path, {
    siteId, expectedVersion: 'valid', change,
  }, { signal });
  const stale = { response: { status: 409 } };
  apiClient.patch.mockRejectedValueOnce(stale);
  await expect(siteOwnerSeoAPI.saveDraft({ siteId, expectedVersion: 'old', change })).rejects.toBe(stale);
});

test('release approval, activation and revocation use distinct exact-version routes', async () => {
  const signal = new AbortController().signal;
  const draft = { expectedGeneration: 5 };
  apiClient.get.mockResolvedValueOnce({ data: { data: ['history-entry'] } })
    .mockResolvedValueOnce({ data: { id: 'release' } });
  apiClient.post.mockResolvedValue({ data: { data: { receipt: 'exact' } } });
  await expect(lifecycleReleaseAPI.history({ signal })).resolves.toEqual(['history-entry']);
  expect(apiClient.get).toHaveBeenLastCalledWith('/site-lifecycle/v1/releases/history', { signal });
  await expect(lifecycleReleaseAPI.review('release/a', { signal })).resolves.toEqual({ id: 'release' });
  expect(apiClient.get).toHaveBeenLastCalledWith('/site-lifecycle/v1/releases/release%2Fa', { signal });
  for (const method of ['approve', 'activate']) {
    await expect(lifecycleReleaseAPI[method]('release/a', draft)).resolves.toEqual({ receipt: 'exact' });
    expect(apiClient.post).toHaveBeenLastCalledWith(`/site-lifecycle/v1/releases/release%2Fa/${method}`, draft);
  }
  await lifecycleReleaseAPI.revoke('approval/a', draft);
  expect(apiClient.post).toHaveBeenLastCalledWith('/site-lifecycle/v1/releases/approvals/approval%2Fa/revoke', draft);
});

test('composer uses exact private draft revision and does not issue a release mutation', async () => {
  const signal = new AbortController().signal;
  const draft = { expectedRevision: 2, layout: { blocks: [] } };
  const path = '/content/v1/composer/pages/draft%2Fpage';
  apiClient.get.mockResolvedValue({ data: { data: { revision: 2 } } });
  apiClient.put.mockResolvedValue({ data: { revision: 3 } });
  await expect(pageComposerAPI.read('draft/page', { signal })).resolves.toEqual({ revision: 2 });
  expect(apiClient.get).toHaveBeenCalledWith(path, { signal });
  await expect(pageComposerAPI.save('draft/page', draft, { signal })).resolves.toEqual({ revision: 3 });
  expect(apiClient.put).toHaveBeenCalledWith(path, draft, { signal });
  expect(apiClient.post).not.toHaveBeenCalled();
});
