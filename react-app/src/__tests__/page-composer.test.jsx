import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import PageComposer from '../pages/PageComposer';

const pageId = 'fixture-page';
const blocks = [
  { id: 'hero', kind: 'hero', title: 'Start here', text: '' },
  { id: 'contact', kind: 'contact', title: 'Say hello', text: '' },
];

test('controls reorder sections and send only an exact private draft, not publication', async () => {
  const api = {
    read: vi.fn(async () => ({ revision: 7, layout: { blocks } })),
    save: vi.fn(async (_page, value) => ({ revision: 8, layout: value.layout })),
  };
  render(<PageComposer pageId={pageId} api={api} canEdit />);
  const move = await screen.findByRole('button', { name: 'Move Contact up' });
  expect(move).toBeEnabled();
  fireEvent.click(move);
  const preview = screen.getByRole('region', { name: 'Draft only preview' });
  expect(
    within(preview)
      .getAllByRole('heading', { level: 3 })
      .map((el) => el.textContent)
  ).toEqual(['Say hello', 'Start here']);
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() =>
    expect(screen.getByRole('status')).toHaveTextContent('Nothing was published.')
  );
  expect(api.save.mock.calls[0].slice(0, 2)).toEqual([
    pageId,
    { expectedRevision: 7, layout: { schemaVersion: 1, blocks: [...blocks].reverse() } },
  ]);
});

test('conflict retains edits and makes destructive refresh explicit', async () => {
  const api = {
    read: vi.fn(async () => ({ revision: 2, layout: { blocks } })),
    save: vi.fn(async () => {
      throw { response: { status: 409 } };
    }),
  };
  render(<PageComposer pageId={pageId} api={api} canEdit />);
  const input = (await screen.findAllByRole('textbox', { name: 'Title' }))[0];
  fireEvent.change(input, { target: { value: 'Edited draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  expect(
    await screen.findByRole('button', { name: 'Discard local edits and reload' })
  ).toBeEnabled();
  expect(input).toHaveValue('Edited draft');
  expect(api.read).toHaveBeenCalledTimes(1);
});

test('approved media, FAQ and services edit an exact contract and remain a private preview', async () => {
  const api = {
    read: vi.fn(async () => ({ revision: 1, layout: { blocks } })),
    save: vi.fn(async () => { throw new Error('synthetic failure'); }),
  };
  render(<PageComposer pageId={pageId} api={api} canEdit mediaOptions={[
    { id: 'approved-cover', label: 'Approved Cover' },
  ]} />);
  await screen.findByRole('button', { name: 'Save draft' });
  expect(screen.getByRole('button', { name: 'Add section' })).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Approved image'), { target: { value: 'approved-cover' } });
  fireEvent.change(screen.getByLabelText('Image description'), { target: { value: 'An approved cover' } });
  const section = screen.getByLabelText('Section to add');
  fireEvent.change(section, { target: { value: 'faq' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add section' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Question' }), {
    target: { value: 'How is it reviewed?' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'Answer' }), {
    target: { value: 'A separate approval.' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Add item' }));
  expect(screen.getAllByRole('textbox', { name: 'Question' })).toHaveLength(2);
  fireEvent.click(screen.getAllByRole('button', { name: 'Remove item' })[1]);
  fireEvent.change(section, { target: { value: 'services' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add section' }));
  const service = screen.getByRole('group', { name: /Services/ });
  const item = within(service).getByRole('group', { name: 'Item 1' });
  fireEvent.change(within(item).getByRole('textbox', { name: 'Title' }), {
    target: { value: 'A workshop' },
  });
  fireEvent.change(within(item).getByRole('textbox', { name: 'Description' }), {
    target: { value: 'One-hour guided work' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Remove Contact' }));
  const preview = within(screen.getByRole('region', { name: 'Draft only preview' }));
  expect(preview.getByText('Selected image: An approved cover')).toBeVisible();
  expect(preview.getByText('How is it reviewed?')).toBeVisible();
  expect(preview.getByText('A workshop')).toBeVisible();
  expect(preview.queryByText('Say hello')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('current edits were kept'));
  const request = api.save.mock.calls[0][1];
  expect(request.expectedRevision).toBe(1);
  expect(request.layout.blocks.map((block) => block.kind)).toEqual(['hero', 'faq', 'services']);
  expect(request.layout.blocks[0]).toMatchObject({
    assetId: 'approved-cover', imageAlt: 'An approved cover',
  });
  expect(preview.getByText('A workshop')).toBeVisible();
});

test('a rejected initial load has no editable controls or optimistic saved state', async () => {
  const api = { read: vi.fn(async () => { throw new Error('not available'); }), save: vi.fn() };
  render(<PageComposer pageId={pageId} api={api} canEdit />);
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Could not load'));
  expect(screen.queryByRole('button', { name: 'Save draft' })).not.toBeInTheDocument();
  expect(api.save).not.toHaveBeenCalled();
});
