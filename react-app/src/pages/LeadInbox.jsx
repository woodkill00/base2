import React, { useEffect, useMemo, useRef, useState } from 'react';
import GlassButton from '../components/glass/GlassButton';
import GlassCard from '../components/glass/GlassCard';
import { leadInboxAPI } from '../services/leadInbox';

const STATUS = { new: 'New', in_progress: 'In progress', handled: 'Handled' };
const NEXT = { new: 'in_progress', in_progress: 'handled', handled: 'in_progress' };
const errors = {
  lead_note_limit: 'This lead has reached the private note limit.',
  lead_invalid_assignee: 'That member is no longer eligible. Reload before assigning someone else.',
  lead_invalid_transition: 'This lead status changed. Reload to review the latest state.',
};
const chooseClass = 'block max-w-full rounded-lg border border-white/20 bg-transparent px-3 py-2';

function message(error) {
  return errors[error?.response?.data?.detail] ?? 'The request could not be completed.';
}

const isDenied = (error) => [401, 403, 404].includes(error?.response?.status);
const readableTime = (value) => new Date(value).toLocaleString();

function SafeField({ value }) {
  const text =
    typeof value === 'string' || typeof value === 'boolean' || typeof value === 'number'
      ? String(value)
      : JSON.stringify(value);
  return <dd className="whitespace-pre-wrap break-words">{text ?? ''}</dd>;
}

export default function LeadInbox({ enabled = false, siteId, actorId, api = leadInboxAPI }) {
  if (!enabled || !siteId || !actorId) return null;
  return (
    <InboxSession
      key={JSON.stringify([siteId, actorId])}
      siteId={siteId}
      actorId={actorId}
      api={api}
    />
  );
}

function InboxSession({ siteId, actorId, api }) {
  const scope = useMemo(() => ({ siteId, actorId }), [siteId, actorId]);
  const [status, setStatus] = useState('');
  const [assignee, setAssignee] = useState('any');
  const [cursor, setCursor] = useState(null);
  const [version, setVersion] = useState(0);
  const [list, setList] = useState({ state: 'loading' });
  const [selected, setSelected] = useState(null);
  const [members, setMembers] = useState([]);
  const [memberText, setMemberText] = useState('');
  const [memberPrefix, setMemberPrefix] = useState('');
  const [denied, setDenied] = useState(false);

  useEffect(() => {
    if (!api.assignees || denied) return undefined;
    const controller = new AbortController();
    api
      .assignees(scope, { signal: controller.signal, prefix: memberPrefix })
      .then((result) => {
        if (!controller.signal.aborted && Array.isArray(result.items)) setMembers(result.items);
      })
      .catch(() => {}); // Self-assignment remains available. Never broaden the member lookup.
    return () => controller.abort();
  }, [api, denied, memberPrefix, scope, version]);

  useEffect(() => {
    if (denied) return undefined;
    const controller = new AbortController();
    const assignment = assignee === 'any' || assignee === 'unassigned' ? assignee : 'member';
    api
      .list(
        scope,
        {
          status,
          assignment,
          assigneeId: assignment === 'member' ? assignee : undefined,
          cursor,
        },
        { signal: controller.signal }
      )
      .then((page) => {
        if (!controller.signal.aborted) setList({ ...page, state: 'ready' });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (isDenied(error)) {
          setDenied(true);
          setSelected(null);
          setMembers([]);
          setList({ state: 'denied' });
        } else setList({ state: 'failed' });
      });
    return () => controller.abort();
  }, [api, denied, scope, status, assignee, cursor, version]);

  const people = [
    { id: actorId, displayName: 'Me' },
    ...members.filter(({ id }) => id && id !== actorId),
  ];
  const memberLabel = (id) =>
    people.find((person) => person.id === id)?.displayName ?? 'Site member';
  const move = (nextCursor) => {
    setSelected(null);
    setList({ state: 'loading' });
    setCursor(nextCursor);
    setVersion((value) => value + 1);
  };
  const refreshAfterSave = () => setVersion((value) => value + 1);

  return (
    <section aria-label="Lead inbox" className="min-w-0 space-y-4">
      <header>
        <h2 className="text-xl font-semibold">Lead inbox</h2>
        <p className="text-sm opacity-80">
          Private form submissions. Updates and notes do not send messages.
        </p>
      </header>
      {denied ? (
        <p role="alert">Lead inbox is not available for this site or account.</p>
      ) : (
        <>
          <div className="flex flex-wrap gap-4">
            <label>
              Status
              <select
                className={chooseClass}
                value={status}
                onChange={(event) => {
                  setStatus(event.target.value);
                  move(null);
                }}
              >
                <option value="">All statuses</option>
                {Object.entries(STATUS).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Assignment
              <select
                className={chooseClass}
                value={assignee}
                onChange={(event) => {
                  setAssignee(event.target.value);
                  move(null);
                }}
              >
                <option value="any">Any assignment</option>
                <option value="unassigned">Unassigned</option>
                {!['any', 'unassigned'].includes(assignee) &&
                  !people.some(({ id }) => id === assignee) && (
                    <option value={assignee}>Selected member</option>
                  )}
                {people.map(({ id, displayName }) => (
                  <option key={id} value={id}>
                    {displayName}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              setMemberPrefix(memberText.trim());
            }}
          >
            <label>
              Find an eligible site member
              <input
                className={chooseClass}
                type="search"
                maxLength={80}
                value={memberText}
                onChange={(event) => setMemberText(event.target.value)}
              />
            </label>
            <GlassButton type="submit">Find members</GlassButton>
          </form>
          <GlassCard>
            <div className="space-y-3 p-4">
              {list.state === 'loading' && <p role="status">Loading leads…</p>}
              {list.state === 'failed' && (
                <div role="alert">
                  Could not load leads.{' '}
                  <GlassButton type="button" onClick={() => move(null)}>
                    Try again
                  </GlassButton>
                </div>
              )}
              {list.state === 'ready' && list.items.length === 0 && (
                <p>No leads match these filters.</p>
              )}
              {list.state === 'ready' && list.items.length > 0 && (
                <ul aria-label="Lead results" className="space-y-2">
                  {list.items.map((lead) => (
                    <li className="flex flex-wrap items-center gap-2" key={lead.submissionId}>
                      <GlassButton
                        type="button"
                        aria-pressed={lead.submissionId === selected}
                        onClick={() => setSelected(lead.submissionId)}
                      >
                        {lead.formKey} · {readableTime(lead.receivedAt)}
                      </GlassButton>
                      <span>
                        {STATUS[lead.status]} ·{' '}
                        {lead.assigneeId ? memberLabel(lead.assigneeId) : 'Unassigned'}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              <div className="flex flex-wrap gap-2">
                {cursor && (
                  <GlassButton type="button" onClick={() => move(null)}>
                    First page
                  </GlassButton>
                )}
                {list.nextCursor && (
                  <GlassButton type="button" onClick={() => move(list.nextCursor)}>
                    Next page
                  </GlassButton>
                )}
              </div>
            </div>
          </GlassCard>
          {selected && (
            <LeadDetail
              key={selected}
              id={selected}
              scope={scope}
              api={api}
              version={version}
              people={people}
              memberLabel={memberLabel}
              onSave={refreshAfterSave}
            />
          )}
        </>
      )}
    </section>
  );
}

function LeadDetail({ id, scope, api, version, people, memberLabel, onSave }) {
  const [lead, setLead] = useState(null);
  const [notice, setNotice] = useState('');
  const [conflict, setConflict] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [assignment, setAssignment] = useState('keep');
  const [transition, setTransition] = useState(false);
  const [reload, setReload] = useState(0);
  const pending = useRef(null);
  useEffect(() => () => pending.current?.abort(), []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    api
      .detail(scope, id, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (data.submissionId === id) setLead(data);
        else {
          setLead(null);
          setNotice('This lead is no longer available.');
          setNote('');
          setAssignment('keep');
          setTransition(false);
        }
        setConflict(false);
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        setLead(null);
        if (isDenied(error)) {
          setNote('');
          setAssignment('keep');
          setTransition(false);
          setNotice('This lead is no longer available.');
        } else setNotice('Could not load this lead.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [scope, api, id, reload, version]);

  async function save(event) {
    event.preventDefault();
    if (
      !lead ||
      pending.current ||
      conflict ||
      loading ||
      (!transition && assignment === 'keep' && !note.trim())
    )
      return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setNotice('');
    const setting = assignment !== 'keep' && assignment !== 'clear';
    const patch = {
      expectedRevision: lead.revision,
      ...(transition ? { status: NEXT[lead.status] } : {}),
      assignment: setting ? 'set' : assignment,
      ...(setting ? { assigneeId: assignment } : {}),
      ...(note.trim() ? { note: note.trim() } : {}),
    };
    try {
      await api.patch(scope, id, patch, { signal: controller.signal });
      if (!controller.signal.aborted) {
        setLoading(true);
        setNote('');
        setAssignment('keep');
        setTransition(false);
        setNotice('Lead updated. Nothing was sent.');
        onSave();
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error?.response?.data?.detail === 'lead_revision_conflict') {
        setConflict(true);
        setNotice(
          'Someone changed this lead. Review the latest version before applying your edits again.'
        );
      } else if (isDenied(error)) {
        setLead(null);
        setNote('');
        setAssignment('keep');
        setTransition(false);
        setNotice('This lead is no longer available.');
      } else setNotice(message(error));
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function review() {
    setTransition(false);
    setAssignment('keep');
    setNotice('Reloading. Your unfinished note is kept until access is checked.');
    setReload((value) => value + 1);
  }

  return (
    <GlassCard>
      <section aria-label="Lead details" className="min-w-0 space-y-3 p-4">
        <h3 className="text-lg font-semibold">Lead details</h3>
        {notice && <p role="status">{notice}</p>}
        {loading && <p role="status">Loading lead details…</p>}
        {conflict && (
          <GlassButton type="button" onClick={review}>
            Review latest version
          </GlassButton>
        )}
        {!loading && lead && (
          <>
            <p>
              {lead.formKey} · {STATUS[lead.status]} ·{' '}
              {lead.assigneeId ? memberLabel(lead.assigneeId) : 'Unassigned'}
            </p>
            <dl aria-label="Submitted form fields" className="space-y-1">
              {Object.entries(lead.fields).map(([name, value]) => (
                <div key={name}>
                  <dt className="break-words font-semibold">{name}</dt>
                  <SafeField value={value} />
                </div>
              ))}
            </dl>
            <h4 className="font-semibold">Private notes</h4>
            {lead.notes.length === 0 ? (
              <p>No private notes.</p>
            ) : (
              <ul className="space-y-2">
                {lead.notes.map((entry) => (
                  <li key={entry.id} className="break-words">
                    <p>
                      {memberLabel(entry.authorId)} · {readableTime(entry.createdAt)}
                    </p>
                    <p className="whitespace-pre-wrap">{entry.body}</p>
                  </li>
                ))}
              </ul>
            )}
            <form onSubmit={save}>
              <fieldset disabled={busy || conflict} className="space-y-3">
                <legend>Update this lead</legend>
                <label>
                  Assign to
                  <select
                    className={chooseClass}
                    value={assignment}
                    onChange={(event) => setAssignment(event.target.value)}
                  >
                    <option value="keep">Keep current assignment</option>
                    <option value="clear">Unassigned</option>
                    {!['keep', 'clear'].includes(assignment) &&
                      !people.some(({ id }) => id === assignment) && (
                        <option value={assignment}>Selected member</option>
                      )}
                    {people.map(({ id: memberId, displayName }) => (
                      <option key={memberId} value={memberId}>
                        {displayName}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <input
                    type="checkbox"
                    checked={transition}
                    onChange={(event) => setTransition(event.target.checked)}
                  />{' '}
                  {lead.status === 'handled'
                    ? 'Reopen as in progress'
                    : `Set status to ${STATUS[NEXT[lead.status]]}`}
                </label>
                <label className="block">
                  New private note
                  <textarea
                    className={`${chooseClass} w-full`}
                    value={note}
                    maxLength={2000}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </label>
                <GlassButton
                  type="submit"
                  disabled={!transition && assignment === 'keep' && !note.trim()}
                >
                  Save changes
                </GlassButton>
              </fieldset>
            </form>
          </>
        )}
      </section>
    </GlassCard>
  );
}
