import React, { useEffect, useId, useRef, useState } from 'react';
import { lifecycleReleaseAPI } from '../services/lifecycleRelease';
import './site-release-review.css';

const EMPTY = [];
const CHECK_STATUS = {
  pending: 'Checks have not run. Run the release checks before approving.',
  stale: 'Checks have expired. Run fresh release checks before approving.',
  failed: 'Checks did not pass. Fix the issues and run the checks again.',
  healthy: 'Release checks passed. Review the changes before approving.',
};
const SURFACES = {
  pages: 'Pages',
  navigation: 'Navigation',
  metadata: 'Search and sharing metadata',
  redirects: 'Redirects',
  media: 'Media references',
};

const safeError = (error) => {
  const status = error?.response?.status;
  const detail = error?.response?.data?.detail;
  if (status === 403 && detail === 'recent_reauthentication_required') {
    return 'Sign in again to confirm your identity, then review and retry.';
  }
  if (status === 404 || status === 401 || status === 403) {
    return 'This release is not available with your current access.';
  }
  if (status === 409) {
    return 'The active release, approval, or check evidence changed. Review the refreshed release before trying again.';
  }
  return 'Release information is temporarily unavailable. Refresh and try again.';
};

function scopedApproval(receipt, candidate, review, mode) {
  return (
    receipt &&
    typeof receipt.approvalId === 'string' &&
    receipt.releaseId === candidate &&
    receipt.digest === review?.digest &&
    receipt.expectedGeneration === review?.currentGeneration &&
    receipt.mode === mode
  );
}

function ReleaseReview({ client, candidates, initialReleaseId, canPublish, canRollback }) {
  const id = useId();
  const headingId = `${id}-heading`;
  const [selection, select] = useState(
    initialReleaseId ? { id: initialReleaseId, mode: 'publish' } : null
  );
  const [history, setHistory] = useState({ items: EMPTY, status: 'loading' });
  const [review, setReview] = useState(null);
  const [reviewError, setReviewError] = useState('');
  const [approval, setApproval] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const [notice, setNotice] = useState('');
  const [mutationError, setMutationError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const inFlight = useRef(false);
  const alive = useRef(true);
  const selectedId = selection?.id;
  const selectedMode = selection?.mode;
  const visible = review?.releaseId === selectedId ? review : null;
  const canChange = Boolean(selection && (selectedMode === 'rollback' ? canRollback : canPublish));
  const healthy = visible?.evidence?.status === 'healthy';
  const receiptValid = scopedApproval(approval, selectedId, visible, selectedMode);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setHistory((prev) => ({ ...prev, status: 'loading' }));
    client.history({ signal: controller.signal }).then(
      (response) => {
        if (!controller.signal.aborted) setHistory({ items: response.items, status: 'ready' });
      },
      () => {
        if (!controller.signal.aborted) setHistory({ items: EMPTY, status: 'unavailable' });
      }
    );
    return () => controller.abort();
  }, [client, refresh]);

  useEffect(() => {
    if (!selectedId) return undefined;
    const controller = new AbortController();
    setReview(null);
    setReviewError('');
    setConfirmed(false);
    setApproval(null);
    client.review(selectedId, { signal: controller.signal }).then(
      (response) => {
        if (!controller.signal.aborted) {
          if (response.releaseId !== selectedId) {
            setReviewError(
              'The response did not match the selected release. Refresh to try again.'
            );
          } else {
            setReview(response);
          }
        }
      },
      (error) => {
        if (!controller.signal.aborted) setReviewError(safeError(error));
      }
    );
    return () => controller.abort();
  }, [client, refresh, selectedId, selectedMode]);

  function clearReview() {
    setApproval(null);
    setConfirmed(false);
    setReview(null);
    setReviewError('');
  }

  function pick(nextId, mode) {
    if (inFlight.current) return;
    setNotice('');
    setMutationError('');
    clearReview();
    select({ id: nextId, mode });
    setRefresh((prev) => prev + 1);
  }

  function reload() {
    if (inFlight.current) return;
    setNotice('');
    setMutationError('');
    clearReview();
    setRefresh((prev) => prev + 1);
  }

  async function mutate(kind) {
    if (
      inFlight.current ||
      !canChange ||
      !visible ||
      (kind === 'approve' && (!healthy || !confirmed)) ||
      (kind !== 'approve' && !receiptValid) ||
      (kind === 'activate' && !healthy)
    )
      return;
    const body = {
      digest: visible.digest,
      mode: selectedMode,
      expectedGeneration: visible.currentGeneration,
    };
    inFlight.current = true;
    setBusy(true);
    setNotice('');
    setMutationError('');
    try {
      if (kind === 'approve') {
        const next = await client.approve(selectedId, body);
        if (!alive.current) return;
        if (!scopedApproval(next, selectedId, visible, selectedMode)) {
          setMutationError(
            'The approval did not match this exact review. Refresh before continuing.'
          );
          setApproval(null);
        } else {
          setApproval(next);
          setNotice('Approval recorded. The active site has not changed.');
        }
        setConfirmed(false);
      } else if (kind === 'revoke') {
        const revoked = await client.revoke(approval.approvalId, { mode: selectedMode });
        if (!alive.current) return;
        if (revoked.status !== 'revoked' || revoked.approvalId !== approval.approvalId) {
          setMutationError(
            'Revocation could not be confirmed. Review current release information.'
          );
        } else {
          setNotice('Approval revoked. The active site has not changed.');
        }
        clearReview();
        setRefresh((prev) => prev + 1);
      } else {
        const active = await client.activate(selectedId, {
          ...body,
          approvalId: approval.approvalId,
        });
        if (!alive.current) return;
        if (
          active.releaseId !== selectedId ||
          active.digest !== body.digest ||
          active.generation !== body.expectedGeneration + 1
        ) {
          setMutationError(
            'Activation could not be confirmed. Review release history before continuing.'
          );
        } else {
          setNotice(
            selectedMode === 'rollback' ? 'Previous release restored.' : 'Release activated.'
          );
        }
        // Do not leave a ready-to-act stale receipt or reselect the now-active release.
        clearReview();
        select(null);
        setRefresh((prev) => prev + 1);
      }
    } catch (error) {
      if (!alive.current) return;
      setMutationError(safeError(error));
      clearReview();
      setRefresh((prev) => prev + 1);
    } finally {
      inFlight.current = false;
      if (alive.current) setBusy(false);
    }
  }

  return (
    <section aria-labelledby={headingId} className="site-release-review">
      <header className="site-release-review__head">
        <div>
          <h1 id={headingId}>Site releases</h1>
          <p>Review an exact release before approving publication or rollback.</p>
        </div>
        <button type="button" disabled={busy} onClick={reload}>
          Refresh release information
        </button>
      </header>
      <div role="status" aria-live="polite">
        {notice}
      </div>
      {mutationError && <p role="alert">{mutationError}</p>}
      <section aria-labelledby={`${id}-candidate`}>
        <h2 id={`${id}-candidate`}>Candidates</h2>
        {candidates.length === 0 ? (
          <p>No candidates are available to review.</p>
        ) : (
          <ul className="site-release-review__list">
            {candidates.map((candidate) => (
              <li key={candidate.id}>
                <button type="button" disabled={busy} onClick={() => pick(candidate.id, 'publish')}>
                  Review {candidate.label}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
      {selection && (
        <section aria-labelledby={`${id}-review`} aria-busy={busy}>
          <h2 id={`${id}-review`}>
            {selectedMode === 'rollback' ? 'Rollback review' : 'Publish review'}
          </h2>
          {reviewError ? (
            <p role="alert">{reviewError}</p>
          ) : !visible ? (
            <p role="status">Loading the selected release…</p>
          ) : (
            <>
              <dl>
                <div>
                  <dt>Release fingerprint</dt>
                  <dd>
                    <code>{visible.digest}</code>
                  </dd>
                </div>
                <div>
                  <dt>Current generation</dt>
                  <dd>{visible.currentGeneration}</dd>
                </div>
                {visible.evidence.checkedAt && (
                  <div>
                    <dt>Last checked</dt>
                    <dd>
                      <time dateTime={visible.evidence.checkedAt}>
                        {visible.evidence.checkedAt}
                      </time>
                    </dd>
                  </div>
                )}
              </dl>
              <p>{CHECK_STATUS[visible.evidence.status] || 'Current check status is unknown.'}</p>
              {Object.entries(SURFACES).map(([key, label]) => {
                const entries = visible.changes[key] || [];
                return (
                  <details key={key} open={entries.length > 0 || undefined}>
                    <summary>
                      {label} ({entries.length})
                    </summary>
                    {entries.length === 0 ? (
                      <p>No changes.</p>
                    ) : (
                      <ul>
                        {entries.map((entry) => (
                          <li key={entry}>{entry}</li>
                        ))}
                      </ul>
                    )}
                  </details>
                );
              })}
              {!canChange ? (
                <p>You can review this release, but you cannot change the active site.</p>
              ) : receiptValid ? (
                <div className="site-release-review__actions">
                  <button
                    type="button"
                    disabled={busy || !healthy}
                    onClick={() => mutate('activate')}
                  >
                    {selectedMode === 'rollback'
                      ? 'Restore approved release'
                      : 'Activate approved release'}
                  </button>
                  <button type="button" disabled={busy} onClick={() => mutate('revoke')}>
                    Revoke approval
                  </button>
                </div>
              ) : (
                <div className="site-release-review__actions">
                  <label>
                    <input
                      type="checkbox"
                      disabled={busy || !healthy}
                      checked={confirmed}
                      onChange={(event) => setConfirmed(event.target.checked)}
                    />
                    I reviewed this exact release and understand which changes will become active.
                  </label>
                  <button
                    type="button"
                    disabled={busy || !healthy || !confirmed}
                    onClick={() => mutate('approve')}
                  >
                    {selectedMode === 'rollback' ? 'Approve this rollback' : 'Approve this release'}
                  </button>
                </div>
              )}
            </>
          )}
        </section>
      )}
      <section aria-labelledby={`${id}-history`}>
        <h2 id={`${id}-history`}>Release history</h2>
        {history.status === 'loading' && <p role="status">Loading release history…</p>}
        {history.status === 'unavailable' && (
          <p role="alert">Release history is not available. Refresh to retry.</p>
        )}
        {history.status === 'ready' && history.items.length === 0 && (
          <p>No releases have been activated.</p>
        )}
        <ol className="site-release-review__list">
          {history.items.map((item, index) => (
            <li key={item.generation}>
              <strong>
                {item.mode === 'rollback' ? 'Rollback' : 'Publication'} {item.generation}
                {index === 0 ? ' (active)' : ''}
              </strong>{' '}
              <time dateTime={item.activatedAt}>{item.activatedAt}</time>{' '}
              {canRollback && index > 0 && item.releaseId !== history.items[0].releaseId && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => pick(item.releaseId, 'rollback')}
                >
                  Review rollback to generation {item.generation}
                </button>
              )}
            </li>
          ))}
        </ol>
      </section>
    </section>
  );
}

/** Integrator supplies a stable, private scope key; remount across user/site changes. */
export default function SiteReleaseReview({
  scopeKey,
  client = lifecycleReleaseAPI,
  candidates = EMPTY,
  initialReleaseId,
  canPublish = false,
  canRollback = false,
}) {
  if (!scopeKey) return null;
  return (
    <ReleaseReview
      key={scopeKey}
      client={client}
      candidates={candidates}
      initialReleaseId={initialReleaseId}
      canPublish={canPublish}
      canRollback={canRollback}
    />
  );
}
