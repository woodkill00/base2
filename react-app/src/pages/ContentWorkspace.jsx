import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import AppShell from '../components/glass/AppShell';
import GlassButton from '../components/glass/GlassButton';
import GlassCard from '../components/glass/GlassCard';
import Navigation from '../components/Navigation';
import { ExportWorkspace, ImportWorkspace } from '../components/content/WorkspaceJobs';
import RecordInspector from '../components/content/RecordInspector';
import SchemaBuilder from '../components/content/SchemaBuilder';
import { contentWorkspaceAPI, normalizeWorkspaceError } from '../services/contentWorkspace';
import { readWorkspaceRecord, validPublicContent } from '../services/workspaceRecord';
import { useAuth } from '../contexts/AuthContext';
import SettingsDraftGuard from '../components/SettingsDraftGuard';
import PublicContentFields from '../components/content/PublicContentFields';
import { siteManifest } from '../config/siteRuntime';
import '../styles/workspace-contrast.css';

const TABS = ['Records', 'Schemas', 'Imports', 'Exports'];
const TAB_HASHES = Object.fromEntries(TABS.map((item) => [item.toLowerCase(), item]));

const messageFor = (error) => {
  const normalized = normalizeWorkspaceError(error);
  if (normalized.status === 403 || normalized.status === 404)
    return 'This workspace is not available for your account.';
  if (normalized.status === 409)
    return 'The workspace changed elsewhere. Refresh before trying again.';
  const code = error?.response?.data?.detail || normalized.code;
  const reviewErrors = {
    content_review_no_independent_reviewer:
      'No independent reviewer is eligible. Ask an organization owner or administrator to add an active non-author owner/admin through organization administration, then submit again.',
    content_review_independent_reviewer_required:
      'An independent reviewer must approve this revision.',
    content_review_stale:
      'The content or policy changed. Reload the current revision and request a new review.',
    content_review_authorship_unknown:
      'Authorship is unknown. An authorized editor must explicitly adopt the complete snapshot before review.',
    content_review_required: 'Valid independent review is required before publication.',
    workspace_policy_unavailable:
      'The shared workspace policy is unavailable. Publication is blocked safely.',
  };
  if (Object.hasOwn(reviewErrors, code)) return reviewErrors[code];
  if (normalized.status === 422) return 'Review the highlighted workspace values and try again.';
  return 'The content workspace is temporarily unavailable; the request could not be confirmed. Refresh before retrying; a change may have completed.';
};

const emptyDraft = () => ({
  title: '',
  slug: '',
  values: {},
  publicContent: { excerpt: '', body: '' },
});
const noInternalDraftNavigation = () => false;

export default function ContentWorkspace(props) {
  const { user } = useAuth();
  const scopeKey = `${siteManifest.siteId}:${user?.id || 'anonymous'}`;
  const canEdit =
    Array.isArray(user?.permissions) && user.permissions.includes('content-workspace.write');
  return <WorkspaceContent {...props} key={scopeKey} scopeKey={scopeKey} canEdit={canEdit} />;
}

function WorkspaceContent({ locale = 'en', scopeKey, canEdit }) {
  const location = useLocation();
  const recordEpoch = useRef(0);
  useEffect(
    () => () => {
      recordEpoch.current += 1;
    },
    []
  );
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const activeSearch = searchParams.get('workspace_q') || '';
  const requestedTabKey = location.hash.slice(1).toLowerCase();
  const tab = TAB_HASHES[requestedTabKey] || 'Records';
  const canonicalTabHash = TAB_HASHES[requestedTabKey] ? `#${requestedTabKey}` : '#records';
  const [definitions, setDefinitions] = useState([]);
  const [selectedType, setSelectedType] = useState('');
  const [records, setRecords] = useState([]);
  const [schema, setSchema] = useState(null);
  const [activeRecord, setActiveRecord] = useState(null);
  const [creating, setCreating] = useState(false);
  const [recordEditing, setRecordEditing] = useState(false);
  const compactAuthoring = tab === 'Records' && (creating || recordEditing);
  // Structured controls remain present after save/discard and on a fresh detail open.
  // Keep mobile presentation independent of draft/edit state; desktop grid is unchanged.
  const compactDetails = compactAuthoring || (tab === 'Records' && activeRecord !== null);
  const [draft, setDraft] = useState(emptyDraft);
  const [saving, setSaving] = useState(false);
  const createOperation = useRef({ busy: false, createdId: null });
  const [createBlocked, setCreateBlocked] = useState(false);
  const [recordDraftActive, setRecordDraftActive] = useState(false);
  const reportRecordDraftState = useCallback((active) => {
    // Editing or a mutation supersedes any older in-flight detail read immediately.
    if (active) recordEpoch.current += 1;
    setRecordDraftActive(active);
  }, []);
  const createDirty = creating && JSON.stringify(draft) !== JSON.stringify(emptyDraft());
  const protectDraft = createDirty || recordDraftActive || saving || createBlocked;
  useEffect(() => {
    if (!protectDraft) return undefined;
    const protect = (event) => {
      event.preventDefault();
      event.returnValue = '';
    };
    globalThis.addEventListener('beforeunload', protect);
    return () => globalThis.removeEventListener('beforeunload', protect);
  }, [protectDraft]);
  const discardDrafts = useCallback(() => {
    recordEpoch.current += 1;
    setDraft(emptyDraft());
    setCreating(false);
    setActiveRecord(null);
    setRecordDraftActive(false);
    setCreateBlocked(false);
    setSaving(false);
    createOperation.current = { busy: false, createdId: null };
  }, []);
  const [searchDraft, setSearchDraft] = useState(activeSearch);
  const [views, setViews] = useState([]);
  const [showViewEditor, setShowViewEditor] = useState(false);
  const [viewTitle, setViewTitle] = useState('');
  const [savingView, setSavingView] = useState(false);
  const [loading, setLoading] = useState(true);
  const [recordsLoading, setRecordsLoading] = useState(false);
  const [error, setError] = useState('');
  const activeSearchSchemaVersion = activeSearch ? schema?.version : null;
  const titleSearchAvailable = Boolean(schema?.fields?.some((field) => field.fieldKey === 'title'));

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      contentWorkspaceAPI.capabilities({ signal: controller.signal }),
      contentWorkspaceAPI.definitions({ signal: controller.signal }),
    ])
      .then(([, result]) => {
        if (controller.signal.aborted) return;
        const items = Array.isArray(result?.items) ? result.items : [];
        setDefinitions(items);
        setSelectedType(items[0]?.typeKey || '');
      })
      .catch((caught) => {
        if (caught?.name !== 'CanceledError') setError(messageFor(caught));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!selectedType || tab !== 'Records') return undefined;
    if (activeSearch && typeof activeSearchSchemaVersion !== 'number') return undefined;
    if (activeSearch && !titleSearchAvailable) {
      setError('This content type does not expose a searchable title field.');
      return undefined;
    }
    const controller = new AbortController();
    setRecordsLoading(true);
    setError('');
    contentWorkspaceAPI
      .records(selectedType, {
        signal: controller.signal,
        ...(activeSearch
          ? {
              query: {
                filters: [{ field: 'title', operator: 'contains', value: activeSearch }],
                sort: ['slug'],
                fields: [],
                expand: [],
                limit: 25,
              },
            }
          : {}),
      })
      .then((result) => {
        if (!controller.signal.aborted) {
          setRecords(Array.isArray(result?.items) ? result.items : []);
        }
      })
      .catch((caught) => {
        if (caught?.name !== 'CanceledError') setError(messageFor(caught));
      })
      .finally(() => {
        if (!controller.signal.aborted) setRecordsLoading(false);
      });
    return () => controller.abort();
  }, [activeSearch, activeSearchSchemaVersion, selectedType, tab, titleSearchAvailable]);

  useEffect(() => {
    if (!selectedType) return undefined;
    const selectedDefinition = definitions.find((item) => item.typeKey === selectedType);
    if (!selectedDefinition?.version) return undefined;
    const controller = new AbortController();
    contentWorkspaceAPI
      .definition(selectedType, selectedDefinition.version, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setSchema(result);
      })
      .catch((caught) => {
        if (caught?.name !== 'CanceledError') setError(messageFor(caught));
      });
    return () => controller.abort();
  }, [definitions, selectedType]);

  useEffect(() => {
    if (!selectedType) return undefined;
    const controller = new AbortController();
    contentWorkspaceAPI
      .views(selectedType, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) {
          setViews(Array.isArray(result?.items) ? result.items : []);
        }
      })
      .catch((caught) => {
        if (caught?.name !== 'CanceledError') setError(messageFor(caught));
      });
    return () => controller.abort();
  }, [selectedType]);

  useEffect(() => {
    recordEpoch.current += 1;
    setActiveRecord(null);
  }, [selectedType]);

  const openRecord = async (record) => {
    if (protectDraft) return;
    setCreating(false);
    if (activeRecord?.id !== record.id) setActiveRecord(null);
    const epoch = ++recordEpoch.current;
    setError('');
    try {
      const [detail, versions] = await Promise.all([
        contentWorkspaceAPI.record(selectedType, record.id),
        contentWorkspaceAPI.versions(selectedType, record.id),
      ]);
      if (epoch !== recordEpoch.current) return;
      setActiveRecord({
        ...readWorkspaceRecord(detail, {
          recordId: record.id,
          typeKey: selectedType,
          siteId: siteManifest.siteId,
        }),
        history: Array.isArray(versions?.items) ? versions.items : [],
      });
    } catch (caught) {
      if (epoch === recordEpoch.current) setError(messageFor(caught));
    }
  };

  const updateDraft = (fieldKey, value) => {
    setDraft((current) => {
      const next = { ...current, values: { ...current.values, [fieldKey]: value } };
      if (fieldKey === 'title') next.title = value;
      if (fieldKey === 'slug') next.slug = value;
      return next;
    });
  };

  const createRecord = async (event) => {
    event.preventDefault();
    if (
      !canEdit ||
      createOperation.current.busy ||
      createBlocked ||
      !validPublicContent(draft.publicContent)
    )
      return;
    const values = {};
    for (const field of schema?.fields || []) {
      const value =
        field.fieldKey === 'title'
          ? draft.title
          : field.fieldKey === 'slug'
            ? draft.slug
            : draft.values[field.fieldKey];
      if (value !== undefined && value !== '') values[field.fieldKey] = value;
      if (field.required && (value === undefined || value === '')) {
        setError(`${field.label} is required.`);
        return;
      }
    }
    if (!draft.title.trim() || !draft.slug.trim()) {
      setError('Title and slug are required.');
      return;
    }
    const epoch = recordEpoch.current;
    createOperation.current.busy = true;
    setSaving(true);
    setError('');
    let committed = false;
    try {
      const created = await contentWorkspaceAPI.createRecord(selectedType, {
        title: draft.title.trim(),
        slug: draft.slug.trim(),
        values,
        publicContent: draft.publicContent,
      });
      committed = true;
      if (epoch !== recordEpoch.current) return;
      if (typeof created?.id !== 'string' || !created.id)
        throw new Error('content_record_detail_invalid');
      createOperation.current.createdId = created.id;
      const updated = await contentWorkspaceAPI.record(selectedType, created.id);
      if (epoch !== recordEpoch.current) return;
      const detail = readWorkspaceRecord(updated, {
        recordId: created.id,
        typeKey: selectedType,
        siteId: siteManifest.siteId,
        minimumVersion: created.version,
      });
      setRecords((current) => [detail, ...current.filter((item) => item.id !== detail.id)]);
      setActiveRecord({ ...detail, history: [] });
      setDraft(emptyDraft());
      setCreating(false);
      createOperation.current.createdId = null;
    } catch (caught) {
      if (epoch !== recordEpoch.current) return;
      const status = caught?.response?.status;
      if (committed || !status || status === 409 || status >= 500) setCreateBlocked(true);
      setError(messageFor(caught));
    } finally {
      if (epoch === recordEpoch.current) {
        createOperation.current.busy = false;
        setSaving(false);
      }
    }
  };

  const reloadCreation = async () => {
    if (createOperation.current.busy) return;
    const epoch = recordEpoch.current;
    createOperation.current.busy = true;
    setSaving(true);
    try {
      const id = createOperation.current.createdId;
      let detail = null;
      if (id) {
        const result = await contentWorkspaceAPI.record(selectedType, id);
        detail = readWorkspaceRecord(result, {
          recordId: id,
          typeKey: selectedType,
          siteId: siteManifest.siteId,
        });
      }
      const result = await contentWorkspaceAPI.records(selectedType);
      if (epoch !== recordEpoch.current) return;
      if (!Array.isArray(result?.items)) throw new Error('content_record_list_invalid');
      setRecords(result.items);
      setActiveRecord(detail ? { ...detail, history: [] } : null);
      setDraft(emptyDraft());
      setCreating(false);
      setCreateBlocked(false);
      setError('');
      createOperation.current.createdId = null;
    } catch (caught) {
      if (epoch === recordEpoch.current) setError(messageFor(caught));
    } finally {
      if (epoch === recordEpoch.current) {
        createOperation.current.busy = false;
        setSaving(false);
      }
    }
  };

  const submitSearch = (event) => {
    event.preventDefault();
    if (protectDraft) return;
    const next = new URLSearchParams(searchParams);
    const value = searchDraft.trim();
    if (value) next.set('workspace_q', value);
    else next.delete('workspace_q');
    setSearchParams(next, { replace: true });
    setActiveRecord(null);
  };

  const currentQuery = () => ({
    filters: activeSearch ? [{ field: 'title', operator: 'contains', value: activeSearch }] : [],
    sort: ['slug'],
    fields: [],
    expand: [],
    limit: 25,
  });

  const saveView = async (event) => {
    event.preventDefault();
    if (!viewTitle.trim()) {
      setError('View name is required.');
      return;
    }
    setSavingView(true);
    setError('');
    try {
      const created = await contentWorkspaceAPI.createView(selectedType, {
        title: viewTitle.trim(),
        query: currentQuery(),
        visibility: 'private',
        sharedRoles: [],
      });
      setViews((current) => [...current.filter((item) => item.id !== created.id), created]);
      setViewTitle('');
      setShowViewEditor(false);
    } catch (caught) {
      setError(messageFor(caught));
    } finally {
      setSavingView(false);
    }
  };

  const executeView = async (viewId) => {
    if (!viewId || protectDraft) return;
    setRecordsLoading(true);
    setError('');
    try {
      const result = await contentWorkspaceAPI.executeView(selectedType, viewId);
      setRecords(Array.isArray(result?.items) ? result.items : []);
      setActiveRecord(null);
    } catch (caught) {
      setError(messageFor(caught));
    } finally {
      setRecordsLoading(false);
    }
  };

  const selected = useMemo(
    () => definitions.find((item) => item.typeKey === selectedType),
    [definitions, selectedType]
  );
  const reportJobError = (value) => setError(typeof value === 'string' ? value : messageFor(value));
  const selectTab = (item) => {
    if (protectDraft) return;
    navigate(
      { pathname: location.pathname, search: location.search, hash: item.toLowerCase() },
      { replace: true }
    );
  };
  const moveTabFocus = (event, index) => {
    const keys = { ArrowRight: 1, ArrowLeft: -1, Home: -index, End: TABS.length - 1 - index };
    if (!(event.key in keys)) return;
    event.preventDefault();
    const nextIndex = (index + keys[event.key] + TABS.length) % TABS.length;
    const nextTab = TABS[nextIndex];
    selectTab(nextTab);
    globalThis.document?.getElementById(`workspace-tab-${nextTab.toLowerCase()}`)?.focus();
  };

  return (
    <AppShell
      headerTitle="Content workspace"
      sidebarItems={TABS}
      sidebarActivePath={`${location.pathname}${canonicalTabHash}`}
    >
      <SettingsDraftGuard
        dirty={protectDraft}
        locale={locale}
        title="Leave content workspace?"
        fallbackFocusId="workspace-detail"
        allowInternalNavigation={noInternalDraftNavigation}
        onDiscard={discardDrafts}
      />
      <div
        className={`base2-workspace mx-auto max-w-7xl space-y-6 py-8 ${compactDetails ? 'px-0 sm:px-4' : 'px-4'}`}
      >
        <Navigation />
        <style>{`
          .base2-workspace { container: workspace / inline-size; }
          .workspace-panels { display: grid; grid-template-columns: minmax(0, 1fr); gap: 1.25rem; }
          @container workspace (min-width: 54rem) {
            .workspace-panels { grid-template-columns: minmax(21rem, 0.32fr) minmax(0, 1fr); }
          }
          .workspace-detail-card { container: workspace-detail-card / inline-size; }
          /* Prefer a second row to breaking either confirmation label. */
          .workspace-record-confirmation .workspace-record-action-row { flex-wrap: wrap; }
          .workspace-record-confirmation .workspace-record-action-row > .base2-button {
            max-inline-size: 100%;
          }
          .volcano-layout .workspace-record-confirmation { scroll-margin-block-start: 0.5rem; }
          @container workspace (max-width: 20rem) {
            .workspace-type-body { padding-inline: 0.375rem; }
            /* Keep the Records panel inset and free width from the outer card,
               rather than clipping the native Saved views label or arrow. */
            .workspace-detail-card:has(.workspace-panel[data-tab='Records'][data-compact-details='false']) {
              padding-inline: 0.25rem;
            }
            .workspace-panel[data-tab='Imports'] .workspace-import-policy { padding-inline: 0.5rem; }
            .workspace-panel .workspace-record-action-row > .base2-button { padding-inline: 0.6rem; }
          }
          @container workspace-detail-card (max-width: 24rem) {
            /* Both the create form and selected-record inspector already
               provide an inset around the compact public authoring fields. */
            .workspace-panel[data-tab="Records"][data-compact-details="true"] .workspace-public-text { padding-inline: 0; }
            .workspace-panel[data-tab="Imports"] { padding-inline: 0; }
            /* Reclaim nested insets before permitting control labels to wrap. */
            .workspace-panel:is([data-tab="Exports"], [data-tab="Schemas"]) {
              padding-inline: 0.5rem;
            }
            .workspace-export-form,
            .workspace-schema-builder { padding-inline: 0.625rem; }
            .workspace-export-fieldset { min-inline-size: 0; }
            .workspace-export-field { flex: 1 1 8rem; min-inline-size: 0; padding-inline: 0.5rem; }
            .workspace-export-field > input { flex: none; }
            .workspace-export-action.base2-button,
            .workspace-schema-preset-action.base2-button { padding-inline: 0.625rem; }
            .workspace-panel[data-tab="Records"][data-compact-details="false"] { padding-inline: 0.5rem; }
            .workspace-saved-views { flex-direction: column; align-items: stretch; padding-inline: 0; }
            .workspace-saved-views > label { inline-size: 100%; }
            .workspace-secure-file-action { flex: 1 1 100%; min-inline-size: 0; }
            .workspace-record-confirmation { padding-inline: 0.5rem; }
            .workspace-record-action-row { flex-wrap: wrap; }
            .workspace-record-action-row > .base2-button { flex: 1 1 100%; min-inline-size: 0; }
          }
          .workspace-records-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr));
            gap: 1.25rem;
          }
          /* Keep the established asymmetric list/detail layout when both panes fit.
             Enlarged type and edit forms still use the existing reflow rules. */
          @media (min-width: 80rem) {
            @container workspace-detail-card (min-width: 37.25rem) {
              .workspace-records-grid[data-editing="false"] {
                grid-template-columns: minmax(15rem, 0.8fr) minmax(18rem, 1.2fr);
              }
            }
          }
          .workspace-records-grid > * { min-inline-size: 0; }
          .workspace-records-grid[data-editing="true"] { grid-template-columns: minmax(0, 1fr); }
        `}</style>
        <header className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-[0.2em] text-violet-300">
            Structured content
          </p>
          <h1 className="text-3xl font-semibold tracking-tight">Content workspace</h1>
          <p className="max-w-3xl text-sm opacity-80">
            Model, review, publish, and recover site information without custom code.
          </p>
        </header>

        <div
          role="tablist"
          aria-label="Content workspace sections"
          className="flex flex-wrap gap-2"
        >
          {TABS.map((item, index) => (
            <GlassButton
              key={item}
              id={`workspace-tab-${item.toLowerCase()}`}
              role="tab"
              aria-selected={tab === item}
              aria-controls="workspace-tab-panel"
              tabIndex={tab === item ? 0 : -1}
              variant={tab === item ? 'primary' : 'ghost'}
              disabled={protectDraft}
              onClick={() => selectTab(item)}
              onKeyDown={(event) => moveTabFocus(event, index)}
            >
              {item}
            </GlassButton>
          ))}
        </div>

        <div
          id="workspace-tab-panel"
          role="tabpanel"
          aria-labelledby={`workspace-tab-${tab.toLowerCase()}`}
        >
          {error ? (
            <div role="alert" className="rounded-xl border border-red-400/40 bg-red-950/30 p-4">
              {error}
            </div>
          ) : null}
          {loading ? <p role="status">Loading workspace…</p> : null}
          {!loading && definitions.length === 0 ? (
            <GlassCard>
              <div className="p-8 text-center">
                <h2 className="text-xl font-semibold">No content schemas yet</h2>
                <p className="mt-2 text-sm opacity-75">
                  Create a bounded schema or choose a preset to begin.
                </p>
              </div>
            </GlassCard>
          ) : null}

          {!loading && definitions.length > 0 ? (
            <div className="workspace-panels">
              <GlassCard className="min-w-0">
                <div className="workspace-type-body p-4">
                  <label htmlFor="workspace-type" className="text-sm font-medium">
                    Content type
                  </label>
                  <select
                    id="workspace-type"
                    value={selectedType}
                    disabled={protectDraft}
                    onChange={(event) => {
                      setSchema(null);
                      setSelectedType(event.target.value);
                    }}
                    className="mt-2 min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                  >
                    <option value="">Choose a type</option>
                    {definitions.map((item) => (
                      <option key={`${item.typeKey}-${item.version}`} value={item.typeKey}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </div>
              </GlassCard>
              <GlassCard className="min-w-0 workspace-detail-card">
                <section
                  id="workspace-detail"
                  data-tab={tab}
                  data-compact-details={compactDetails}
                  tabIndex={-1}
                  aria-labelledby="workspace-panel-title"
                  aria-busy={recordsLoading}
                  className={`workspace-panel min-h-64 ${compactDetails ? 'min-w-0 p-0 sm:p-6' : 'p-6'}`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 id="workspace-panel-title" className="text-xl font-semibold">
                        {tab === 'Schemas' ? 'Schema' : tab}
                        {selected ? ` · ${selected.name}` : ''}
                      </h2>
                      <p className="mt-1 text-xs uppercase tracking-wider opacity-65">
                        {tab === 'Schemas' && schema
                          ? `${schema.status} · version ${schema.version}`
                          : 'Tenant-scoped · version protected'}
                      </p>
                    </div>
                    {tab === 'Records' && canEdit ? (
                      <GlassButton
                        variant="primary"
                        disabled={!schema || protectDraft}
                        onClick={() => {
                          recordEpoch.current += 1;
                          setActiveRecord(null);
                          setDraft(emptyDraft());
                          setCreating(true);
                        }}
                      >
                        New record
                      </GlassButton>
                    ) : null}
                  </div>
                  {tab === 'Records' ? (
                    <>
                      {protectDraft && (
                        <p role="status" className="mt-3 text-sm text-amber-200">
                          Finish or explicitly discard record drafts before switching content.
                        </p>
                      )}
                      <form
                        role="search"
                        aria-label="Search records"
                        onSubmit={submitSearch}
                        className="mt-5 flex flex-col gap-3 sm:flex-row"
                      >
                        <label className="flex-1 space-y-1 text-sm font-medium">
                          <span>Search records</span>
                          <input
                            type="search"
                            value={searchDraft}
                            onChange={(event) => setSearchDraft(event.target.value)}
                            maxLength={200}
                            className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                          />
                        </label>
                        <div className="flex items-end gap-2">
                          <GlassButton type="submit" variant="primary">
                            Search
                          </GlassButton>
                          {activeSearch ? (
                            <GlassButton
                              type="button"
                              variant="ghost"
                              onClick={() => {
                                setSearchDraft('');
                                const next = new URLSearchParams(searchParams);
                                next.delete('workspace_q');
                                setSearchParams(next, { replace: true });
                              }}
                            >
                              Clear
                            </GlassButton>
                          ) : null}
                        </div>
                      </form>
                      <div className="workspace-saved-views mt-3 flex flex-col gap-3 rounded-xl border border-white/10 p-3 sm:flex-row sm:items-end">
                        <label className="block min-w-0 flex-1 space-y-1 text-sm font-medium">
                          <span>Saved views</span>
                          <select
                            disabled={protectDraft}
                            defaultValue=""
                            onChange={(event) => executeView(event.target.value)}
                            className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                          >
                            <option value="">Choose a saved view</option>
                            {views.map((view) => (
                              <option key={view.id} value={view.id}>
                                {view.title}
                              </option>
                            ))}
                          </select>
                        </label>
                        <GlassButton
                          type="button"
                          variant="ghost"
                          onClick={() => setShowViewEditor(true)}
                        >
                          Save view
                        </GlassButton>
                      </div>
                      {showViewEditor ? (
                        <form
                          onSubmit={saveView}
                          className="mt-3 flex flex-col gap-3 rounded-xl border border-white/10 p-3 sm:flex-row sm:items-end"
                        >
                          <label className="flex-1 space-y-1 text-sm font-medium">
                            <span>View name</span>
                            <input
                              value={viewTitle}
                              onChange={(event) => setViewTitle(event.target.value)}
                              maxLength={120}
                              required
                              className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                            />
                          </label>
                          <GlassButton type="submit" variant="primary" disabled={savingView}>
                            {savingView ? 'Saving…' : 'Save private view'}
                          </GlassButton>
                          <GlassButton
                            type="button"
                            variant="ghost"
                            disabled={savingView}
                            onClick={() => setShowViewEditor(false)}
                          >
                            Cancel
                          </GlassButton>
                        </form>
                      ) : null}
                      {creating ? (
                        <form
                          onSubmit={createRecord}
                          className="mt-5 min-w-0 space-y-4 rounded-2xl border border-violet-300/30 bg-violet-950/15 p-2 sm:p-5"
                        >
                          <div>
                            <h3 className="text-lg font-semibold">Create {selectedType} record</h3>
                            <p className="mt-1 text-sm opacity-70">
                              The draft remains private until its workflow explicitly publishes it.
                            </p>
                          </div>
                          <fieldset
                            disabled={saving || createBlocked || !canEdit}
                            className="grid gap-4 md:grid-cols-2"
                          >
                            <label className="space-y-1 text-sm font-medium">
                              <span>Title</span>
                              <input
                                value={draft.title}
                                onChange={(event) => updateDraft('title', event.target.value)}
                                required
                                maxLength={240}
                                className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                              />
                            </label>
                            <label className="space-y-1 text-sm font-medium">
                              <span>Slug</span>
                              <input
                                value={draft.slug}
                                onChange={(event) => updateDraft('slug', event.target.value)}
                                required
                                pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
                                maxLength={160}
                                className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                              />
                            </label>
                            {(schema?.fields || [])
                              .filter((field) => !['title', 'slug'].includes(field.fieldKey))
                              .map((field) => (
                                <label
                                  key={field.fieldKey}
                                  className="space-y-1 text-sm font-medium"
                                >
                                  <span>{field.label}</span>
                                  {field.fieldKind === 'long_text' ? (
                                    <textarea
                                      value={draft.values[field.fieldKey] || ''}
                                      onChange={(event) =>
                                        updateDraft(field.fieldKey, event.target.value)
                                      }
                                      required={field.required}
                                      rows={4}
                                      className="w-full rounded-xl border border-white/20 bg-slate-950/80 p-3"
                                    />
                                  ) : field.fieldKind === 'boolean' ? (
                                    <input
                                      type="checkbox"
                                      checked={Boolean(draft.values[field.fieldKey])}
                                      onChange={(event) =>
                                        updateDraft(field.fieldKey, event.target.checked)
                                      }
                                      className="block size-6"
                                    />
                                  ) : field.fieldKind === 'enum' ? (
                                    <select
                                      value={draft.values[field.fieldKey] || ''}
                                      onChange={(event) =>
                                        updateDraft(field.fieldKey, event.target.value)
                                      }
                                      required={field.required}
                                      className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                                    >
                                      <option value="">Choose {field.label.toLowerCase()}</option>
                                      {(field.validation?.choices || []).map((choice) => (
                                        <option key={choice} value={choice}>
                                          {choice}
                                        </option>
                                      ))}
                                    </select>
                                  ) : (
                                    <input
                                      type={
                                        {
                                          integer: 'number',
                                          decimal: 'number',
                                          date: 'date',
                                          datetime: 'datetime-local',
                                          email: 'email',
                                          url: 'url',
                                        }[field.fieldKind] || 'text'
                                      }
                                      value={draft.values[field.fieldKey] || ''}
                                      onChange={(event) =>
                                        updateDraft(
                                          field.fieldKey,
                                          field.fieldKind === 'integer'
                                            ? event.target.value === ''
                                              ? ''
                                              : Number.parseInt(event.target.value, 10)
                                            : field.fieldKind === 'datetime' && event.target.value
                                              ? new Date(event.target.value).toISOString()
                                              : event.target.value
                                        )
                                      }
                                      required={field.required}
                                      className="min-h-11 w-full rounded-xl border border-white/20 bg-slate-950/80 px-3"
                                    />
                                  )}
                                </label>
                              ))}
                          </fieldset>
                          <PublicContentFields
                            value={draft.publicContent}
                            disabled={saving || createBlocked || !canEdit}
                            onChange={(publicContent) =>
                              setDraft((current) => ({ ...current, publicContent }))
                            }
                          />
                          {createBlocked && (
                            <div role="alert">
                              <p>
                                This creation could not be confirmed. Keep your draft until you
                                explicitly reload; do not create it again blindly.
                              </p>
                              <GlassButton type="button" disabled={saving} onClick={reloadCreation}>
                                Discard draft and reload records
                              </GlassButton>
                            </div>
                          )}
                          <div className="flex flex-wrap gap-3">
                            <GlassButton
                              type="submit"
                              variant="primary"
                              disabled={
                                saving ||
                                createBlocked ||
                                !canEdit ||
                                !validPublicContent(draft.publicContent)
                              }
                            >
                              {saving ? 'Creating…' : 'Create draft'}
                            </GlassButton>
                            <GlassButton
                              type="button"
                              variant="ghost"
                              disabled={saving || createBlocked}
                              onClick={() => {
                                setDraft(emptyDraft());
                                setCreating(false);
                              }}
                            >
                              Cancel
                            </GlassButton>
                          </div>
                        </form>
                      ) : null}
                      {recordsLoading ? (
                        <p role="status" className="mt-5">
                          Loading records…
                        </p>
                      ) : records.length ? (
                        <div
                          className="mt-5 workspace-records-grid"
                          data-editing={compactAuthoring}
                        >
                          <ul className="divide-y divide-white/10" aria-label="Records">
                            {records.map((record) => (
                              <li key={record.id} className="border-white/10 py-4">
                                <button
                                  type="button"
                                  aria-label={`Open ${record.title}`}
                                  aria-current={activeRecord?.id === record.id ? 'true' : undefined}
                                  disabled={protectDraft}
                                  onClick={() => openRecord(record)}
                                  className="min-h-11 w-full rounded-xl p-2 text-left hover:bg-white/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-300"
                                >
                                  <strong>{record.title}</strong>
                                  <p className="text-sm opacity-70">
                                    /{record.slug} · {record.state} · version {record.version}
                                  </p>
                                </button>
                              </li>
                            ))}
                          </ul>
                          <div
                            role="region"
                            aria-label="Record details"
                            className={`min-h-48 rounded-2xl border border-white/10 bg-black/10 ${compactDetails ? 'min-w-0 p-2 sm:p-5' : 'p-5'}`}
                          >
                            {activeRecord ? (
                              <RecordInspector
                                key={`${selectedType}:${activeRecord.id}`}
                                locale={locale}
                                canEdit={canEdit}
                                scopeKey={scopeKey}
                                onDraftStateChange={reportRecordDraftState}
                                onEditingChange={setRecordEditing}
                                typeKey={selectedType}
                                schema={schema}
                                record={activeRecord}
                                onChanged={(updated) => {
                                  // Every accepted snapshot, including same-version review changes,
                                  // supersedes any detail read started before this completion.
                                  recordEpoch.current += 1;
                                  setActiveRecord(updated);
                                  setRecords((current) =>
                                    current.map((item) =>
                                      item.id === updated.id ? { ...item, ...updated } : item
                                    )
                                  );
                                }}
                                onError={reportJobError}
                              />
                            ) : (
                              <div className="grid min-h-40 place-items-center text-center text-sm opacity-70">
                                Choose a record to inspect its fields and history.
                              </div>
                            )}
                          </div>
                        </div>
                      ) : (
                        <p className="mt-5 text-sm opacity-75">No records match this view.</p>
                      )}
                    </>
                  ) : tab === 'Schemas' ? (
                    schema ? (
                      <div className="mt-5 space-y-3">
                        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                          {(schema.fields || []).map((field) => (
                            <article
                              key={field.fieldKey}
                              className="workspace-schema-field rounded-2xl border border-white/10 bg-white/5 p-4"
                            >
                              <h3 className="font-semibold">{field.label}</h3>
                              <p className="mt-1 text-sm opacity-70">
                                {field.fieldKind.replaceAll('_', ' ')} ·{' '}
                                {field.required ? 'required' : 'optional'}
                              </p>
                              <code className="mt-3 block text-xs text-violet-300">
                                {field.fieldKey}
                              </code>
                            </article>
                          ))}
                        </div>
                        <p className="text-sm opacity-70">
                          Published schemas are immutable. Changes are previewed in a new version
                          before publication.
                        </p>
                        <SchemaBuilder
                          currentSchema={schema}
                          onCreated={(result) => {
                            setDefinitions((current) => [
                              ...current.filter((item) => item.typeKey !== result.typeKey),
                              {
                                ...result,
                                name:
                                  result.typeKey === schema?.typeKey ? schema.name : result.typeKey,
                              },
                            ]);
                          }}
                          onError={reportJobError}
                        />
                      </div>
                    ) : (
                      <p role="status" className="mt-5">
                        Loading schema…
                      </p>
                    )
                  ) : tab === 'Imports' ? (
                    <ImportWorkspace
                      key={`import-${selectedType}`}
                      typeKey={selectedType}
                      schemaVersion={schema?.version}
                      onError={reportJobError}
                    />
                  ) : (
                    <ExportWorkspace
                      key={`export-${selectedType}`}
                      typeKey={selectedType}
                      schema={schema}
                      onError={reportJobError}
                    />
                  )}
                </section>
              </GlassCard>
            </div>
          ) : null}
        </div>
      </div>
    </AppShell>
  );
}
