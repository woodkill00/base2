import { useEffect, useId, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import GlassButton from '../glass/GlassButton';
import GlassCard from '../glass/GlassCard';

export type SeoMetadata = {
  title?: string;
  description?: string;
  canonicalPath?: string;
  shareImagePath?: string;
};

export type SeoRedirect = { sourcePath: string; targetPath: string; statusCode: 301 | 308 };

export type SeoDraft = {
  siteId: string;
  version: string;
  pages: readonly { path: string; title: string; public: boolean; metadata: SeoMetadata }[];
  redirects: readonly SeoRedirect[];
  approvedShareImagePaths: readonly string[];
};

export type SeoDraftChange =
  | { type: 'metadata'; path: string; metadata: SeoMetadata }
  | ({ type: 'upsertRedirect' } & SeoRedirect)
  | { type: 'removeRedirect'; sourcePath: string };

type LoadRequest = { siteId: string; signal: AbortSignal };
type SaveRequest = LoadRequest & { expectedVersion: string; change: SeoDraftChange };
type Props = {
  siteId: string;
  loadDraft: (_request: LoadRequest) => Promise<SeoDraft>;
  saveDraft: (_request: SaveRequest) => Promise<SeoDraft>;
};

const control = 'base2-input w-full min-w-0 rounded-[var(--radius-lg)] px-3 py-2';
const emptyMetadata: Required<SeoMetadata> = {
  title: '',
  description: '',
  canonicalPath: '',
  shareImagePath: '',
};
const emptyRedirect: SeoRedirect = { sourcePath: '', targetPath: '', statusCode: 308 };

function normalizeLocalPath(value: string) {
  if (value.length > 256 || !value.startsWith('/') || value.includes('//')) return null;
  if (value === '/') return value;
  const normalized = value.endsWith('/') ? value.slice(0, -1) : value;
  const segments = normalized.slice(1).split('/');
  return segments.every(
    (segment) => /^[A-Za-z0-9._~-]+$/.test(segment) && segment !== '.' && segment !== '..'
  )
    ? normalized
    : null;
}

function statusOf(error: unknown): unknown {
  if (!error || typeof error !== 'object') return null;
  if ('status' in error) return error.status;
  if (
    'response' in error &&
    error.response &&
    typeof error.response === 'object' &&
    'status' in error.response
  ) {
    return error.response.status;
  }
  return null;
}

function scopedDraft(draft: SeoDraft, siteId: string): boolean {
  return (
    draft?.siteId === siteId &&
    typeof draft.version === 'string' &&
    draft.version.trim().length > 0 &&
    Array.isArray(draft.pages) &&
    Array.isArray(draft.redirects) &&
    Array.isArray(draft.approvedShareImagePaths)
  );
}

// Changing site unmounts the entire editing session before the new site renders.
export default function SeoRedirectEditor(props: Props) {
  if (!props.siteId) return null;
  return <ScopedSeoEditor key={props.siteId} {...props} />;
}

function ScopedSeoEditor({ siteId, loadDraft, saveDraft }: Props) {
  const baseId = useId();
  const [draft, setDraft] = useState<SeoDraft | null>(null);
  const [selected, setSelected] = useState('');
  const [edits, setEdits] = useState<Record<string, Required<SeoMetadata>>>({});
  const [redirect, setRedirect] = useState(emptyRedirect);
  const [editingSource, setEditingSource] = useState('');
  const [versionCheckNeeded, setVersionCheckNeeded] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const write = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    if (write.current) {
      write.current.abort();
      write.current = null;
      setSaving(false);
    }
    void (async () => {
      try {
        const result = await loadDraft({ siteId, signal: controller.signal });
        if (controller.signal.aborted) return;
        if (!scopedDraft(result, siteId)) throw new Error('Unexpected draft identity');
        setDraft(result);
        setSelected(
          (old) =>
            result.pages.find((page) => page.path === old)?.path ?? result.pages[0]?.path ?? ''
        );
        setVersionCheckNeeded(false);
      } catch (caught) {
        if (controller.signal.aborted) return;
        const denied = statusOf(caught) === 403 || statusOf(caught) === 404;
        setDraft(null);
        setError(
          denied
            ? 'SEO drafts are not available for this site.'
            : 'Could not load the SEO draft. Try again.'
        );
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [loadDraft, refresh, siteId]);

  useEffect(() => () => write.current?.abort(), []);

  const reload = () => {
    if (write.current) return;
    setEdits({});
    setRedirect(emptyRedirect);
    setEditingSource('');
    setStatus('');
    setError('');
    setRefresh((count) => count + 1);
  };

  const mutate = async (change: SeoDraftChange) => {
    if (!draft || loading || versionCheckNeeded || write.current) return;
    const controller = new AbortController();
    write.current = controller;
    setSaving(true);
    setStatus('');
    setError('');
    try {
      const next = await saveDraft({
        siteId,
        expectedVersion: draft.version,
        change,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (!scopedDraft(next, siteId) || next.version === draft.version)
        throw new Error('Unexpected draft version');
      setDraft(next);
      if (change.type === 'metadata') {
        setEdits((old) => {
          const remaining = { ...old };
          delete remaining[change.path];
          return remaining;
        });
      } else {
        setRedirect(emptyRedirect);
        setEditingSource('');
      }
      setStatus('Draft saved. Public pages are unchanged.');
    } catch (caught) {
      if (controller.signal.aborted) return;
      const code = statusOf(caught);
      if (code === 403 || code === 404) {
        setDraft(null);
        setEdits({});
        setError('SEO drafts are not available for this site.');
      } else if (code === 409 || code === 412) {
        setVersionCheckNeeded(true);
        setError(
          'This draft changed elsewhere. Copy any unsaved edits you want to keep, then reload the latest draft.'
        );
      } else if (code === 422 || code === 400) {
        setError('The draft was not saved. Review the paths and values, then try again.');
      } else {
        setVersionCheckNeeded(true);
        setError(
          'The save could not be confirmed. Reload the latest draft before making another change.'
        );
      }
    } finally {
      if (!controller.signal.aborted) {
        write.current = null;
        setSaving(false);
      }
    }
  };

  const page = draft?.pages.find(({ path }) => path === selected) ?? draft?.pages[0];
  const metadata = page
    ? (edits[page.path] ?? { ...emptyMetadata, ...page.metadata })
    : emptyMetadata;
  const publicPaths = draft?.pages.filter((row) => row.public).map((row) => row.path) ?? [];
  const disabled = saving || versionCheckNeeded;

  const editMetadata = (field: keyof SeoMetadata, value: string) => {
    if (page) setEdits((old) => ({ ...old, [page.path]: { ...metadata, [field]: value } }));
  };

  const submitMetadata = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!page) return;
    const replacement: SeoMetadata = {};
    for (const field of ['title', 'description', 'canonicalPath', 'shareImagePath'] as const) {
      if (metadata[field].trim()) replacement[field] = metadata[field].trim();
    }
    if (
      (replacement.canonicalPath && !publicPaths.includes(replacement.canonicalPath)) ||
      (replacement.shareImagePath &&
        !draft?.approvedShareImagePaths.includes(replacement.shareImagePath))
    ) {
      setError('Choose an available canonical page and share image, or clear the overrides.');
      return;
    }
    void mutate({ type: 'metadata', path: page.path, metadata: replacement });
  };

  const submitRedirect = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const sourcePath = normalizeLocalPath(redirect.sourcePath);
    if (
      !sourcePath ||
      !publicPaths.includes(redirect.targetPath) ||
      sourcePath === redirect.targetPath
    ) {
      setError('Enter an old local path and choose a different public page.');
      return;
    }
    if (!editingSource && draft?.redirects.some((item) => item.sourcePath === sourcePath)) {
      setError('A draft redirect already uses this path. Choose Edit next to that redirect.');
      return;
    }
    void mutate({ type: 'upsertRedirect', ...redirect, sourcePath });
  };

  return (
    <section aria-labelledby={`${baseId}-heading`} className="grid min-w-0 gap-4">
      <div>
        <h2 id={`${baseId}-heading`}>SEO &amp; Redirects</h2>
        <p>Draft changes go through release review before they affect the public site.</p>
      </div>
      {error ? <p role="alert">{error}</p> : null}
      {status ? <p role="status">{status}</p> : null}
      {loading ? <p role="status">Loading SEO draft…</p> : null}
      {!loading && (!draft || versionCheckNeeded) ? (
        <div>
          <GlassButton variant="secondary" onClick={reload}>
            {draft ? 'Discard edits and reload latest draft' : 'Retry loading draft'}
          </GlassButton>
        </div>
      ) : null}
      {!loading && draft ? (
        <>
          <GlassCard className="min-w-0 p-4">
            <h3>Page metadata</h3>
            {page ? (
              <form
                aria-label="Page metadata"
                className="grid min-w-0 gap-3"
                onSubmit={submitMetadata}
              >
                <fieldset className="grid min-w-0 gap-3" disabled={saving}>
                  <label className="grid gap-1">
                    Page
                    <select
                      className={control}
                      value={page.path}
                      onChange={(event) => setSelected(event.target.value)}
                    >
                      {draft.pages.map((item) => (
                        <option key={item.path} value={item.path}>
                          {item.title} ({item.path})
                        </option>
                      ))}
                    </select>
                  </label>
                  <p>Leave a field blank to use the site default.</p>
                  <label className="grid gap-1">
                    Search title
                    <input
                      className={control}
                      readOnly={versionCheckNeeded}
                      maxLength={180}
                      value={metadata.title}
                      onChange={(event) => editMetadata('title', event.target.value)}
                    />
                  </label>
                  <label className="grid gap-1">
                    Search description
                    <textarea
                      className={control}
                      readOnly={versionCheckNeeded}
                      maxLength={320}
                      value={metadata.description}
                      onChange={(event) => editMetadata('description', event.target.value)}
                    />
                  </label>
                  <label className="grid gap-1">
                    Canonical page
                    <select
                      className={control}
                      disabled={versionCheckNeeded}
                      value={metadata.canonicalPath}
                      onChange={(event) => editMetadata('canonicalPath', event.target.value)}
                    >
                      <option value="">This page (default)</option>
                      {metadata.canonicalPath && !publicPaths.includes(metadata.canonicalPath) ? (
                        <option value={metadata.canonicalPath}>
                          Unavailable: {metadata.canonicalPath}
                        </option>
                      ) : null}
                      {publicPaths.map((path) => (
                        <option key={path} value={path}>
                          {path}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="grid gap-1">
                    Share image
                    <select
                      className={control}
                      disabled={versionCheckNeeded}
                      value={metadata.shareImagePath}
                      onChange={(event) => editMetadata('shareImagePath', event.target.value)}
                    >
                      <option value="">No override (default)</option>
                      {metadata.shareImagePath &&
                      !draft.approvedShareImagePaths.includes(metadata.shareImagePath) ? (
                        <option value={metadata.shareImagePath}>
                          Unavailable: {metadata.shareImagePath}
                        </option>
                      ) : null}
                      {draft.approvedShareImagePaths.map((path) => (
                        <option key={path} value={path}>
                          {path}
                        </option>
                      ))}
                    </select>
                  </label>
                </fieldset>
                <div>
                  <GlassButton type="submit" disabled={disabled || !edits[page.path]}>
                    Save page metadata draft
                  </GlassButton>
                </div>
              </form>
            ) : (
              <p>There are no pages to edit.</p>
            )}
          </GlassCard>

          <GlassCard className="min-w-0 p-4">
            <h3>Redirects</h3>
            {!draft.redirects.length ? (
              <p>No redirects in this draft.</p>
            ) : (
              <ul className="grid min-w-0 gap-2">
                {draft.redirects.map((item) => (
                  <li key={item.sourcePath} className="grid min-w-0 gap-2">
                    <p className="break-all">
                      {item.sourcePath} → {item.targetPath} ({item.statusCode})
                    </p>
                    <div className="flex flex-wrap gap-2">
                      <GlassButton
                        variant="secondary"
                        aria-label={`Edit redirect ${item.sourcePath}`}
                        disabled={disabled}
                        onClick={() => {
                          setRedirect(item);
                          setEditingSource(item.sourcePath);
                        }}
                      >
                        Edit
                      </GlassButton>
                      <GlassButton
                        variant="secondary"
                        aria-label={`Remove redirect ${item.sourcePath} from draft`}
                        disabled={disabled}
                        onClick={() => {
                          void mutate({ type: 'removeRedirect', sourcePath: item.sourcePath });
                        }}
                      >
                        Remove from draft
                      </GlassButton>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {publicPaths.length ? (
              <form
                aria-label="Redirect draft"
                className="grid min-w-0 gap-3"
                onSubmit={submitRedirect}
              >
                <fieldset className="grid min-w-0 gap-3" disabled={saving}>
                  <label className="grid gap-1">
                    Old path
                    <input
                      className={control}
                      required
                      maxLength={256}
                      readOnly={Boolean(editingSource) || versionCheckNeeded}
                      value={redirect.sourcePath}
                      onChange={(event) =>
                        setRedirect({ ...redirect, sourcePath: event.target.value })
                      }
                    />
                  </label>
                  <label className="grid gap-1">
                    Destination page
                    <select
                      className={control}
                      required
                      disabled={versionCheckNeeded}
                      value={redirect.targetPath}
                      onChange={(event) =>
                        setRedirect({ ...redirect, targetPath: event.target.value })
                      }
                    >
                      <option value="">Choose a public page</option>
                      {publicPaths.map((path) => (
                        <option key={path} value={path}>
                          {path}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="grid gap-1">
                    Redirect status
                    <select
                      className={control}
                      disabled={versionCheckNeeded}
                      value={redirect.statusCode}
                      onChange={(event) =>
                        setRedirect({
                          ...redirect,
                          statusCode: event.target.value === '301' ? 301 : 308,
                        })
                      }
                    >
                      <option value={308}>308 Permanent Redirect</option>
                      <option value={301}>301 Moved Permanently</option>
                    </select>
                  </label>
                </fieldset>
                <div className="flex flex-wrap gap-2">
                  <GlassButton type="submit" disabled={disabled}>
                    Save redirect draft
                  </GlassButton>
                  {editingSource ? (
                    <GlassButton
                      variant="secondary"
                      disabled={disabled}
                      onClick={() => {
                        setRedirect(emptyRedirect);
                        setEditingSource('');
                      }}
                    >
                      Cancel editing redirect
                    </GlassButton>
                  ) : null}
                </div>
              </form>
            ) : (
              <p>A public destination page is required to add a redirect.</p>
            )}
          </GlassCard>
        </>
      ) : null}
    </section>
  );
}
