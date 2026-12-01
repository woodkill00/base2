import { useEffect, useState } from 'react';
import GlassCard from '../components/glass/GlassCard';

const kinds = { release: 'Release', delivery: 'Form delivery', links: 'Internal links' };
const states = {
  healthy: 'Healthy',
  unknown: 'Unknown',
  disabled: 'Disabled',
  stale: 'Stale',
  partial: 'Partial',
  failed: 'Failed',
};
const sources = {
  release_state: 'Release state',
  recorded_delivery_attempts: 'Recorded delivery attempts',
  approved_public_route_catalog: 'Approved public route catalog',
};
const actions = {
  none: 'No action needed.',
  check_evidence: 'Check whether this source has recorded evidence for this site.',
  review_issue: 'Review the recorded failure.',
  review_partial: 'Review available evidence; some results are missing.',
  wait_for_next_check: 'Wait for the next scheduled check.',
};

function HealthPanel({ loadSummary }) {
  const [phase, setPhase] = useState('loading');
  const [checks, setChecks] = useState([]);
  const [filter, setFilter] = useState('');
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setPhase('loading');
    setChecks([]);
    async function load() {
      try {
        const data = await loadSummary({ signal: controller.signal });
        if (data?.schema_version !== 1 || !Array.isArray(data.checks)) {
          throw new Error('unavailable');
        }
        if (!controller.signal.aborted) {
          setChecks(data.checks);
          setPhase('ready');
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setPhase([401, 403, 404].includes(error?.status) ? 'denied' : 'unavailable');
        }
      }
    }
    load();
    return () => controller.abort();
  }, [loadSummary, refresh]);

  const visible = checks.filter(
    ({ kind, state }) =>
      Object.hasOwn(kinds, kind) && Object.hasOwn(states, state) && (!filter || state === filter)
  );
  return (
    <GlassCard>
      <section aria-label="Site health">
        <h1>Site health</h1>
        {phase === 'loading' && <p role="status">Loading site health…</p>}
        {phase === 'denied' && <p role="alert">You don’t have access to this site’s health.</p>}
        {phase === 'unavailable' && (
          <>
            <p role="alert">Site health is temporarily unavailable.</p>
            <button type="button" onClick={() => setRefresh((n) => n + 1)}>
              Retry
            </button>
          </>
        )}
        {phase === 'ready' && (
          <>
            <label htmlFor="owner-health-status-filter">Filter by status</label>{' '}
            <select
              id="owner-health-status-filter"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
            >
              <option value="">All statuses</option>
              {Object.entries(states).map(([key, name]) => (
                <option key={key} value={key}>
                  {name}
                </option>
              ))}
            </select>
            {!visible.length && <p role="status">No checks match this view.</p>}
            {visible.map((check) => (
              <section key={check.kind} aria-label={kinds[check.kind]}>
                <h2>{kinds[check.kind]}</h2>
                <p>{states[check.state]}</p>
                {Object.hasOwn(sources, check.source) && <p>Source: {sources[check.source]}</p>}
                <p>
                  Last checked:{' '}
                  {check.observed_at && !Number.isNaN(Date.parse(check.observed_at)) ? (
                    <time dateTime={check.observed_at}>
                      {new Date(check.observed_at).toLocaleString()}
                    </time>
                  ) : (
                    'Not recorded'
                  )}
                </p>
                {Number.isInteger(check.failure_count) && (
                  <p>Recorded failures: {check.failure_count}</p>
                )}
                {check.kind === 'links' && check.affected_routes?.length > 0 && (
                  <ul aria-label="Affected public routes">
                    {check.affected_routes.map((path) => (
                      <li key={path} style={{ overflowWrap: 'anywhere' }}>
                        {path}
                      </li>
                    ))}
                  </ul>
                )}
                {Object.hasOwn(actions, check.action) && <p>{actions[check.action]}</p>}
              </section>
            ))}
          </>
        )}
      </section>
    </GlassCard>
  );
}

// Remount when selected site changes: never render the previous site's payload in the new view.
export default function OwnerSiteHealth({ siteKey, loadSummary }) {
  return <HealthPanel key={siteKey} loadSummary={loadSummary} />;
}
