import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe, toHaveNoViolations } from 'jest-axe';
import { expect, test, vi } from 'vitest';
import ReleasedComposerPage from '../components/public/ReleasedComposerPage';
import {
  createReleasedComposerPage,
  isReleasedComposerPage,
} from '../services/releasedComposerPage';

expect.extend(toHaveNoViolations);
const uuid = (tail) => `00000000-0000-4000-8000-${String(tail).padStart(12, '0')}`;
const assetId = uuid(101);
const active = () => ({
  kind: 'active-composer-page',
  siteId: 'fixture-site',
  generation: 4,
  releaseId: uuid(2),
  manifestDigest: 'a'.repeat(64),
  path: '/pilot',
  title: 'The released page',
  page: {
    pageId: uuid(3),
    revision: 2,
    layout: {
      schemaVersion: 1,
      blocks: [
        {
          id: uuid(4),
          kind: 'hero',
          title: 'Hello',
          text: '<b>Plain text</b>',
          assetId,
          imageAlt: 'Mountain view',
        },
        {
          id: uuid(5),
          kind: 'services',
          title: 'Services',
          items: [{ title: 'Editing', text: 'Make it clearer.' }],
        },
        {
          id: uuid(6),
          kind: 'faq',
          title: 'FAQ',
          items: [{ question: 'Where?', answer: 'Locally.' }],
        },
        {
          id: uuid(7),
          kind: 'contact',
          title: 'Talk to us',
          text: 'Send an inquiry on the contact page.',
        },
      ],
    },
  },
  media: { [assetId]: { sha256: 'b'.repeat(64), mediaType: 'image/png' } },
  contactPath: '/contact',
});
const scope = { siteId: 'fixture-site', path: '/pilot' };
const delivery = (binding) => ({
  ...binding,
  url: `/api/test-release-delivery/${binding.siteId}/${binding.generation}/${binding.releaseId}/${binding.manifestDigest}/${binding.assetId}/${binding.sha256}`,
});

test('only trusted exact-release projection produces a renderable, immutable view', () => {
  const raw = active();
  const view = createReleasedComposerPage(raw, scope);
  expect(isReleasedComposerPage(raw)).toBe(false);
  expect(isReleasedComposerPage(view)).toBe(true);
  expect(Object.isFrozen(view.blocks[1].items[0])).toBe(true);
  expect(createReleasedComposerPage(raw.page, scope)).toBeNull();
  expect(createReleasedComposerPage(raw, { ...scope, siteId: 'another-site' })).toBeNull();
  expect(createReleasedComposerPage(raw, { ...scope, path: '/other' })).toBeNull();
  expect(createReleasedComposerPage({ ...raw, releaseId: 'draft' }, scope)).toBeNull();
  expect(createReleasedComposerPage({ ...raw, notes: [{ private: true }] }, scope)).toBeNull();
  raw.page.layout.blocks[0].title = 'Live draft changed';
  expect(view.blocks[0].title).toBe('Hello');
  render(<ReleasedComposerPage view={raw.page} />);
  expect(screen.queryByRole('heading')).not.toBeInTheDocument();
});

test('closed catalog rejects undeclared fields and never resolves incomplete media or invalid layouts', () => {
  const resolveReleasedMedia = vi.fn(delivery);
  const raw = active();
  expect(
    createReleasedComposerPage({ ...raw, media: {} }, { ...scope, resolveReleasedMedia })
  ).toBeNull();
  raw.page.layout.blocks[3].markup = '<b>Generic markup is not supported</b>';
  expect(createReleasedComposerPage(raw, { ...scope, resolveReleasedMedia })).toBeNull();
  expect(resolveReleasedMedia).not.toHaveBeenCalled();
});

test('only local, exact-version media is rendered; missing or unbound resolver hides the image', () => {
  const raw = active();
  const { rerender } = render(
    <ReleasedComposerPage view={createReleasedComposerPage(raw, scope)} />
  );
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
  for (const override of [
    (binding) => ({ ...delivery(binding), url: 'https://example.test/remote.png' }),
    (binding) => ({ ...delivery(binding), url: `/${delivery(binding).url}` }),
    (binding) => ({ ...delivery(binding), url: `${delivery(binding).url}?alias=latest` }),
    (binding) => ({ ...delivery(binding), generation: binding.generation - 1 }),
    (binding) => ({ ...delivery(binding), sha256: 'c'.repeat(64) }),
  ]) {
    rerender(
      <ReleasedComposerPage
        view={createReleasedComposerPage(raw, { ...scope, resolveReleasedMedia: override })}
      />
    );
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  }
  const resolveReleasedMedia = vi.fn(delivery);
  const view = createReleasedComposerPage(raw, { ...scope, resolveReleasedMedia });
  rerender(<ReleasedComposerPage view={view} />);
  expect(screen.getByRole('img', { name: 'Mountain view' })).toHaveAttribute(
    'src',
    delivery(resolveReleasedMedia.mock.calls[0][0]).url
  );
});

test('retains public section order, escapes copy, keeps form data absent, and provides accessible FAQ', async () => {
  const user = userEvent.setup();
  const view = createReleasedComposerPage(active(), scope);
  const { container } = render(
    <main>
      <ReleasedComposerPage view={view} />
    </main>
  );
  expect(screen.getAllByRole('heading', { level: 2 }).map((node) => node.textContent)).toEqual([
    'Hello',
    'Services',
    'FAQ',
    'Talk to us',
  ]);
  expect(screen.getByText('<b>Plain text</b>')).toBeVisible();
  expect(container.querySelector('b, script, form')).toBeNull();
  expect(screen.getByRole('link', { name: 'Contact us' })).toHaveAttribute('href', '/contact');
  const question = screen.getByRole('button', { name: 'Where?' });
  await user.tab();
  expect(question).toHaveFocus();
  expect(question).toHaveAttribute('aria-expanded', 'false');
  await user.keyboard('{Enter}');
  expect(question).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText('Locally.')).toBeVisible();
  expect(await axe(container)).toHaveNoViolations();
});

test('new accepted generation discards interaction state even when it reuses block IDs', async () => {
  const user = userEvent.setup();
  const raw = active();
  const { rerender } = render(
    <ReleasedComposerPage view={createReleasedComposerPage(raw, scope)} />
  );
  await user.click(screen.getByRole('button', { name: 'Where?' }));
  expect(screen.getByRole('button', { name: 'Where?' })).toHaveAttribute('aria-expanded', 'true');
  const next = {
    ...raw,
    generation: raw.generation + 1,
    releaseId: uuid(12),
    title: 'New accepted release',
  };
  rerender(<ReleasedComposerPage view={createReleasedComposerPage(next, scope)} />);
  expect(screen.getByRole('heading', { name: 'New accepted release' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Where?' })).toHaveAttribute('aria-expanded', 'false');
});
