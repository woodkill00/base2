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
