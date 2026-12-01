import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { axe } from 'jest-axe';
import SiteReleaseReview from '../pages/SiteReleaseReview';

const candidate = '00000000-0000-4000-8000-000000000001';
const active = '00000000-0000-4000-8000-000000000002';
const approvalId = '00000000-0000-4000-8000-000000000003';
const digest = 'a'.repeat(64);

function makeClient({ state = 'healthy', history = [] } = {}) {
  return {
    history: vi.fn().mockResolvedValue({ items: history }),
    review: vi.fn().mockImplementation(async (id) => ({
      releaseId: id,
      digest,
      currentGeneration: 3,
      changes: { pages: ['/pricing'], redirects: ['/old'] },
      evidence: { checkedAt: '2026-12-01T10:00:00Z', status: state },
    })),
    approve: vi
      .fn()
      .mockImplementation(async (id, body) => ({ ...body, releaseId: id, approvalId })),
    activate: vi.fn().mockImplementation(async (id, body) => ({
      releaseId: id,
      generation: body.expectedGeneration + 1,
      digest: body.digest,
    })),
    revoke: vi.fn().mockImplementation(async (id) => ({ approvalId: id, status: 'revoked' })),
  };
}

const properties = {
  scopeKey: 'session-a-site-a',
  candidates: [{ id: candidate, label: 'December changes' }],
};
const confirm = () =>
  fireEvent.click(screen.getByRole('checkbox', { name: /reviewed this exact release/i }));

test('requires an explicit exact review and never auto-activates an approval', async () => {
  const client = makeClient();
  render(<SiteReleaseReview {...properties} client={client} canPublish />);
  fireEvent.click(screen.getByRole('button', { name: 'Review December changes' }));
  await screen.findByText('/pricing');
  const approve = screen.getByRole('button', { name: 'Approve this release' });
  expect(approve).toBeDisabled();
  confirm();
  fireEvent.click(approve);
  expect(
    await screen.findByText('Approval recorded. The active site has not changed.')
  ).toBeVisible();
  const expected = { digest, mode: 'publish', expectedGeneration: 3 };
  expect(client.approve).toHaveBeenCalledExactlyOnceWith(candidate, expected);
  expect(client.activate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Activate approved release' }));
  expect(await screen.findByText('Release activated.')).toBeVisible();
  expect(client.activate).toHaveBeenCalledExactlyOnceWith(candidate, { ...expected, approvalId });
});

test('rolls back only an explicitly approved historical release', async () => {
  const client = makeClient({
    history: [
      { releaseId: active, generation: 3, mode: 'publish', activatedAt: '2026-12-01T10:00Z' },
      { releaseId: candidate, generation: 2, mode: 'publish', activatedAt: '2026-11-30T10:00Z' },
    ],
  });
  render(<SiteReleaseReview {...properties} client={client} canRollback />);
  fireEvent.click(await screen.findByRole('button', { name: 'Review rollback to generation 2' }));
  expect(await screen.findByRole('heading', { name: 'Rollback review' })).toBeVisible();
  await screen.findByText('/pricing');
  confirm();
  fireEvent.click(screen.getByRole('button', { name: 'Approve this rollback' }));
  const rollback = await screen.findByRole('button', { name: 'Restore approved release' });
  expect(client.activate).not.toHaveBeenCalled();
  fireEvent.click(rollback);
  expect(await screen.findByText('Previous release restored.')).toBeVisible();
  expect(client.activate).toHaveBeenCalledExactlyOnceWith(candidate, {
    digest,
    expectedGeneration: 3,
    mode: 'rollback',
    approvalId,
  });
});

test.each(['pending', 'stale', 'failed'])('blocks approval when evidence is %s', async (state) => {
  const client = makeClient({ state });
  render(
    <SiteReleaseReview {...properties} client={client} initialReleaseId={candidate} canPublish />
  );
  expect(await screen.findByRole('button', { name: 'Approve this release' })).toBeDisabled();
  expect(screen.getByRole('checkbox')).toBeDisabled();
  expect(client.approve).not.toHaveBeenCalled();
});

test('discarding stale approval cannot retry a write automatically', async () => {
  const client = makeClient();
  client.activate.mockRejectedValueOnce({
    response: { status: 409, data: { detail: 'private raw detail' } },
  });
  render(
    <SiteReleaseReview {...properties} client={client} initialReleaseId={candidate} canPublish />
  );
  await screen.findByText('/pricing');
  confirm();
  fireEvent.click(screen.getByRole('button', { name: 'Approve this release' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Activate approved release' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/review the refreshed release/i);
  expect(screen.queryByText('private raw detail')).toBeNull();
  await waitFor(() => expect(client.review).toHaveBeenCalledTimes(2));
  expect(client.activate).toHaveBeenCalledTimes(1);
  expect(await screen.findByRole('button', { name: 'Approve this release' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Activate approved release' })).toBeNull();
});

test('never accepts a receipt from another revision and clears state on an identity change', async () => {
  const client = makeClient();
  client.approve.mockResolvedValueOnce({
    releaseId: candidate,
    expectedGeneration: 4,
    digest,
    approvalId,
    mode: 'publish',
  });
  const { rerender } = render(
    <SiteReleaseReview {...properties} client={client} initialReleaseId={candidate} canPublish />
  );
  await screen.findByText('/pricing');
  confirm();
  fireEvent.click(screen.getByRole('button', { name: 'Approve this release' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/did not match this exact review/i);
  expect(screen.queryByRole('button', { name: 'Activate approved release' })).toBeNull();
  rerender(<SiteReleaseReview {...properties} scopeKey="session-b-site-b" client={client} />);
  await waitFor(() => expect(screen.queryByText('/pricing')).toBeNull());
  expect(screen.queryByRole('alert')).toBeNull();
  expect(client.activate).not.toHaveBeenCalled();
});

test('read-only review exposes no writes and meets automated accessibility checks', async () => {
  const client = makeClient();
  const { container } = render(
    <main>
      <SiteReleaseReview {...properties} initialReleaseId={candidate} client={client} />
    </main>
  );
  await screen.findByText('You can review this release, but you cannot change the active site.');
  expect(screen.queryByRole('button', { name: 'Approve this release' })).toBeNull();
  const results = await axe(container);
  expect(results.violations).toEqual([]);
});
