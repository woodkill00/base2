import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import LeadInbox from '../pages/LeadInbox';

const scope = { siteId: 'pilot-one', actorId: 'actor-1' };
const person = { id: 'actor-2', displayName: 'Second operator' };
const lead = {
  submissionId: 'lead-1',
  formKey: 'Contact',
  receivedAt: '2026-12-01T12:00:00.000Z',
  status: 'new',
  revision: 3,
  assigneeId: null,
};
const detail = { ...lead, fields: { message: 'Private example text' }, notes: [] };

const fakeApi = () => ({
  list: vi.fn(async () => ({ items: [lead], nextCursor: 'next-fixture' })),
  detail: vi.fn(async () => detail),
  assignees: vi.fn(async () => ({ items: [person] })),
  patch: vi.fn(async () => ({ revision: 4 })),
});

const open = async () => {
  fireEvent.click(await screen.findByRole('button', { name: /^Contact/ }));
  return screen.findByRole('textbox', { name: 'New private note' });
};

test('not mounted or fetched until the authenticated site opts in', () => {
  const api = fakeApi();
  render(<LeadInbox {...scope} api={api} />);
  expect(screen.queryByRole('region', { name: 'Lead inbox' })).not.toBeInTheDocument();
  expect(api.list).not.toHaveBeenCalled();
  expect(api.assignees).not.toHaveBeenCalled();
});

test('private data loads only on selection and renders as text; sends exact scoped patch', async () => {
  const api = fakeApi();
  api.detail.mockResolvedValueOnce({ ...detail, fields: { message: '<b>plain text</b>' } });
  const { container } = render(<LeadInbox {...scope} enabled api={api} />);
  await screen.findByRole('button', { name: /^Contact/ });
  expect(api.detail).not.toHaveBeenCalled();
  const note = await open();
  expect(screen.getByText('<b>plain text</b>')).toBeVisible();
  expect(container.querySelector('b')).toBeNull();
  fireEvent.change(note, { target: { value: '  Follow up internally.  ' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Assign to' }), {
    target: { value: person.id },
  });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Set status to In progress' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Lead updated. Nothing was sent.');
  expect(api.patch.mock.calls[0].slice(0, 3)).toEqual([
    scope,
    lead.submissionId,
    {
      expectedRevision: 3,
      status: 'in_progress',
      assignment: 'set',
      assigneeId: person.id,
      note: 'Follow up internally.',
    },
  ]);
  await waitFor(() => expect(api.detail).toHaveBeenCalledTimes(2));
});

test('filters and page cursors remain scoped and clear old selection', async () => {
  const api = fakeApi();
  render(<LeadInbox {...scope} enabled api={api} />);
  await open();
  fireEvent.change(screen.getByRole('combobox', { name: /^Status/ }), {
    target: { value: 'handled' },
  });
  expect(screen.queryByText('Private example text')).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox', { name: /^Assignment/ }), {
    target: { value: person.id },
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Next page' }));
  await waitFor(() =>
    expect(api.list.mock.calls.at(-1).slice(0, 2)).toEqual([
      scope,
      { status: 'handled', assignment: 'member', assigneeId: person.id, cursor: 'next-fixture' },
    ])
  );
});

test('conflict retains note and requires review before using the new revision', async () => {
  const api = fakeApi();
  api.patch.mockRejectedValueOnce({
    response: { status: 409, data: { detail: 'lead_revision_conflict' } },
  });
  api.detail.mockResolvedValueOnce(detail).mockResolvedValue({ ...detail, revision: 4 });
  render(<LeadInbox {...scope} enabled api={api} />);
  fireEvent.change(await open(), { target: { value: 'Unfinished private note' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  const review = await screen.findByRole('button', { name: 'Review latest version' });
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  expect(screen.getByRole('textbox', { name: 'New private note' })).toHaveValue(
    'Unfinished private note'
  );
  fireEvent.click(review);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() =>
    expect(api.patch.mock.calls[1][2]).toEqual({
      expectedRevision: 4,
      assignment: 'keep',
      note: 'Unfinished private note',
    })
  );
});

test('site or actor change aborts an outstanding private request and does not expose its response', async () => {
  const api = fakeApi();
  let finish;
  api.detail.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      })
  );
  const { rerender } = render(<LeadInbox {...scope} enabled api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: /^Contact/ }));
  await waitFor(() => expect(api.detail).toHaveBeenCalled());
  const signal = api.detail.mock.calls[0][2].signal;
  api.list.mockRejectedValueOnce({ response: { status: 404 } });
  rerender(<LeadInbox siteId="pilot-two" actorId="actor-new" enabled api={api} />);
  await act(async () => finish(detail));
  expect(signal.aborted).toBe(true);
  expect(await screen.findByRole('alert')).toHaveTextContent('not available');
  expect(screen.queryByText('Private example text')).not.toBeInTheDocument();
});

test('directory supports eligible-member prefix filtering subject to the current site account', async () => {
  const api = fakeApi();
  render(<LeadInbox {...scope} enabled api={api} />);
  fireEvent.change(screen.getByRole('searchbox', { name: 'Find an eligible site member' }), {
    target: { value: '  Second  ' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Find members' }));
  await waitFor(() =>
    expect(api.assignees.mock.calls.at(-1)).toEqual([
      scope,
      expect.objectContaining({ prefix: 'Second' }),
    ])
  );
});

test('a mismatched lead response never exposes its fields or enables editing', async () => {
  const api = fakeApi();
  api.detail.mockResolvedValueOnce({ ...detail, submissionId: 'different-lead' });
  render(<LeadInbox {...scope} enabled api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: /^Contact/ }));
  await screen.findByText('This lead is no longer available.');
  expect(screen.queryByText('Private example text')).not.toBeInTheDocument();
  expect(screen.queryByRole('textbox', { name: 'New private note' })).not.toBeInTheDocument();
  expect(api.patch).not.toHaveBeenCalled();
});

test('authority revocation during save clears the private view and pending changes', async () => {
  const api = fakeApi();
  api.patch.mockRejectedValueOnce({ response: { status: 404 } });
  render(<LeadInbox {...scope} enabled api={api} />);
  fireEvent.change(await open(), { target: { value: 'Private unsent input' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('This lead is no longer available.');
  expect(screen.queryByText('Private example text')).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('Private unsent input')).not.toBeInTheDocument();
  expect(api.patch).toHaveBeenCalledTimes(1);
});

test('an unavailable save keeps the private draft note and displays no success status', async () => {
  const api = fakeApi();
  api.patch.mockRejectedValueOnce({ response: { status: 503, data: { detail: 'internal safe marker' } } });
  render(<LeadInbox {...scope} enabled api={api} />);
  const note = await open();
  fireEvent.change(note, { target: { value: 'Try again later' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled());
  expect(note).toHaveValue('Try again later');
  expect(screen.queryByText('Lead updated. Nothing was sent.')).not.toBeInTheDocument();
  expect(screen.queryByText('internal safe marker')).not.toBeInTheDocument();
});
