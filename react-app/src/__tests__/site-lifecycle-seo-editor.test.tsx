import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import SeoRedirectEditor from '../components/site-lifecycle/SeoRedirectEditor';
import type { SeoDraft } from '../components/site-lifecycle/SeoRedirectEditor';

function snapshot(siteId = 'site-a', version = 'v1'): SeoDraft {
  return {
    siteId,
    version,
    pages: [
      { path: '/', title: 'Home', public: true, metadata: {} },
      {
        path: '/about',
        title: 'About',
        public: true,
        metadata: { description: 'Role information' },
      },
      { path: '/future', title: 'Unpublished', public: false, metadata: {} },
    ],
    redirects: [{ sourcePath: '/former', targetPath: '/about', statusCode: 308 }],
    approvedShareImagePaths: ['/media/cover.jpg'],
  };
}

const load = () => vi.fn().mockResolvedValue(snapshot());
const save = () => vi.fn().mockResolvedValue(snapshot('site-a', 'v2'));

describe('Feature 126 SEO and Redirects draft editor', () => {
  it('passes site and version plus only typed edited metadata, without implying live changes', async () => {
    const user = userEvent.setup();
    const loadDraft = load();
    const saveDraft = save();
    render(<SeoRedirectEditor siteId="site-a" loadDraft={loadDraft} saveDraft={saveDraft} />);
    expect(await screen.findByLabelText('Search title')).toHaveValue('');
    expect(loadDraft).toHaveBeenCalledWith({ siteId: 'site-a', signal: expect.any(AbortSignal) });
    await user.selectOptions(screen.getByLabelText('Page'), '/about');
    await user.clear(screen.getByLabelText('Search description'));
    await user.type(screen.getByLabelText('Search title'), '  Search headline ');
    await user.selectOptions(screen.getByLabelText('Share image'), '/media/cover.jpg');
    await user.click(screen.getByRole('button', { name: 'Save page metadata draft' }));
    expect(saveDraft).toHaveBeenCalledOnce();
    expect(saveDraft).toHaveBeenCalledWith({
      siteId: 'site-a',
      expectedVersion: 'v1',
      signal: expect.any(AbortSignal),
      change: {
        type: 'metadata',
        path: '/about',
        metadata: { title: 'Search headline', shareImagePath: '/media/cover.jpg' },
      },
    });
    expect(await screen.findByText('Draft saved. Public pages are unchanged.')).toBeInTheDocument();
  });

  it('normalizes a new redirect, writes removal with the resulting revision, and excludes unpublished targets', async () => {
    const user = userEvent.setup();
    const saved = snapshot('site-a', 'v2');
    const saveDraft = save()
      .mockResolvedValueOnce({
        ...saved,
        redirects: [
          ...saved.redirects,
          { sourcePath: '/old', targetPath: '/about', statusCode: 301 },
        ],
      })
      .mockResolvedValueOnce(snapshot('site-a', 'v3'));
    render(<SeoRedirectEditor siteId="site-a" loadDraft={load()} saveDraft={saveDraft} />);
    await user.type(await screen.findByLabelText('Old path'), '/old/');
    const target = screen.getByLabelText('Destination page');
    expect(target.querySelector('option[value="/future"]')).not.toBeInTheDocument();
    await user.selectOptions(target, '/about');
    await user.selectOptions(screen.getByLabelText('Redirect status'), '301');
    await user.click(screen.getByRole('button', { name: 'Save redirect draft' }));
    await user.click(
      await screen.findByRole('button', { name: 'Remove redirect /old from draft' })
    );
    expect(
      saveDraft.mock.calls.map(([request]) => [request.expectedVersion, request.change])
    ).toEqual([
      ['v1', { type: 'upsertRedirect', sourcePath: '/old', targetPath: '/about', statusCode: 301 }],
      ['v2', { type: 'removeRedirect', sourcePath: '/old' }],
    ]);
    await waitFor(() => expect(screen.queryByText('/old → /about (301)')).not.toBeInTheDocument());
  });

  it('blocks malformed local paths and avoids an accidental replacement of an existing draft redirect', async () => {
    const user = userEvent.setup();
    const saveDraft = save();
    render(<SeoRedirectEditor siteId="site-a" loadDraft={load()} saveDraft={saveDraft} />);
    const source = await screen.findByLabelText('Old path');
    await user.type(source, 'not-a-path');
    await user.selectOptions(screen.getByLabelText('Destination page'), '/about');
    await user.click(screen.getByRole('button', { name: 'Save redirect draft' }));
    expect(screen.getByRole('alert')).toHaveTextContent('old local path');
    await user.clear(source);
    await user.type(source, '/former/');
    await user.click(screen.getByRole('button', { name: 'Save redirect draft' }));
    expect(screen.getByRole('alert')).toHaveTextContent('already uses this path');
    expect(saveDraft).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Edit redirect /former' }));
    expect(source).toHaveAttribute('readonly');
    await user.selectOptions(screen.getByLabelText('Destination page'), '/');
    await user.click(screen.getByRole('button', { name: 'Save redirect draft' }));
    expect(saveDraft.mock.calls[0][0].change).toEqual({
      type: 'upsertRedirect',
      sourcePath: '/former',
      targetPath: '/',
      statusCode: 308,
    });
  });

  it('retains conflicting input for copying and requires explicit reload before another write', async () => {
    const user = userEvent.setup();
    const loadDraft = load()
      .mockResolvedValueOnce(snapshot())
      .mockResolvedValueOnce(snapshot('site-a', 'v4'));
    const saveDraft = save().mockRejectedValueOnce({
      response: { status: 409 },
      message: 'private detail',
    });
    render(<SeoRedirectEditor siteId="site-a" loadDraft={loadDraft} saveDraft={saveDraft} />);
    await user.type(await screen.findByLabelText('Search title'), 'Unsaved title');
    await user.click(screen.getByRole('button', { name: 'Save page metadata draft' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('draft changed elsewhere');
    expect(screen.queryByText('private detail')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Search title')).toHaveValue('Unsaved title');
    expect(screen.getByLabelText('Search title')).toHaveAttribute('readonly');
    expect(screen.getByRole('button', { name: 'Save page metadata draft' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Discard edits and reload latest draft' }));
    expect(await screen.findByLabelText('Search title')).toHaveValue('');
    await user.type(screen.getByLabelText('Search title'), 'New try');
    await user.click(screen.getByRole('button', { name: 'Save page metadata draft' }));
    expect(saveDraft.mock.calls[1][0].expectedVersion).toBe('v4');
  });

  it('ignores a previous site load even when a transport resolves after cancellation', async () => {
    let resolveOld: (_value: SeoDraft) => void = () => undefined;
    const first = new Promise<SeoDraft>((resolve) => {
      resolveOld = resolve;
    });
    const next = {
      ...snapshot('site-b'),
      pages: [{ path: '/', title: 'Site B', public: true, metadata: { title: 'Site B page' } }],
    };
    const loadDraft = load().mockReturnValueOnce(first).mockResolvedValueOnce(next);
    const saveDraft = save();
    const { rerender } = render(
      <SeoRedirectEditor siteId="site-a" loadDraft={loadDraft} saveDraft={saveDraft} />
    );
    expect(screen.getByText('Loading SEO draft…')).toBeInTheDocument();
    rerender(<SeoRedirectEditor siteId="site-b" loadDraft={loadDraft} saveDraft={saveDraft} />);
    expect(await screen.findByLabelText('Search title')).toHaveValue('Site B page');
    await act(async () => resolveOld(snapshot()));
    expect(screen.getByLabelText('Search title')).toHaveValue('Site B page');
    expect(loadDraft.mock.calls[0][0].signal.aborted).toBe(true);
    expect(saveDraft).not.toHaveBeenCalled();
  });

  it('shows no wrong-site content and handles forbidden loads without leaking errors', async () => {
    const user = userEvent.setup();
    const loadDraft = load()
      .mockResolvedValueOnce(snapshot('another-site'))
      .mockRejectedValueOnce({ status: 403, message: 'sensitive' });
    render(<SeoRedirectEditor siteId="site-a" loadDraft={loadDraft} saveDraft={save()} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load');
    expect(screen.queryByText('About (/about)')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry loading draft' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('not available');
    expect(screen.queryByText('sensitive')).not.toBeInTheDocument();
  });

  it('does not accept an invalid save response or silently retry a possibly committed operation', async () => {
    const user = userEvent.setup();
    const saveDraft = save().mockResolvedValueOnce(snapshot('other-site', 'v2'));
    render(<SeoRedirectEditor siteId="site-a" loadDraft={load()} saveDraft={saveDraft} />);
    await user.type(await screen.findByLabelText('Search title'), 'Partial edit');
    await user.click(screen.getByRole('button', { name: 'Save page metadata draft' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('save could not be confirmed');
    expect(screen.getByRole('button', { name: 'Save page metadata draft' })).toBeDisabled();
    expect(screen.getByLabelText('Search title')).toHaveValue('Partial edit');
    expect(saveDraft).toHaveBeenCalledOnce();
  });
  it('has no automated accessibility violations with a loaded synthetic draft', async () => {
    const { container } = render(
      <SeoRedirectEditor siteId="site-a" loadDraft={load()} saveDraft={save()} />
    );
    await screen.findByRole('form', { name: 'Page metadata' });
    const result = await axe(container);
    expect(result.violations).toEqual([]);
  });

  it('aborts an unfinished write when switching sites and cannot surface its result', async () => {
    const user = userEvent.setup();
    let resolveOld: (_value: SeoDraft) => void = () => undefined;
    const pending = new Promise<SeoDraft>((resolve) => {
      resolveOld = resolve;
    });
    const loadDraft = load()
      .mockResolvedValueOnce(snapshot())
      .mockResolvedValueOnce(snapshot('site-b'));
    const saveDraft = save().mockReturnValueOnce(pending);
    const { rerender } = render(
      <SeoRedirectEditor siteId="site-a" loadDraft={loadDraft} saveDraft={saveDraft} />
    );
    await user.type(await screen.findByLabelText('Search title'), 'Old site changes');
    await user.click(screen.getByRole('button', { name: 'Save page metadata draft' }));
    expect(saveDraft).toHaveBeenCalledOnce();
    rerender(<SeoRedirectEditor siteId="site-b" loadDraft={loadDraft} saveDraft={saveDraft} />);
    expect(await screen.findByLabelText('Search title')).toHaveValue('');
    expect(saveDraft.mock.calls[0][0].signal.aborted).toBe(true);
    await act(async () => resolveOld(snapshot('site-a', 'v2')));
    expect(screen.queryByText('Draft saved. Public pages are unchanged.')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Search title')).toHaveValue('');
  });
});
