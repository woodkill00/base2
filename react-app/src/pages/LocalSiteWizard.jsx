import React, { useEffect, useRef, useState } from 'react';

const statuses = {
  queued: 'Request queued. A local runner has not started yet.',
  generating: 'Generating site files.',
  generated: 'Site files generated. This does not mean a preview is running.',
  failed: 'Generation failed. Check the local operator log before starting a new attempt.',
  canceled: 'Generation canceled.',
  expired: 'This generation request expired.',
};

const operatorActions = {
  queued: 'Give the attempt ID to your local operator. They must opt into Preview before starting this request.',
  generating: 'Check status when your local operator finishes. Do not send the same request again.',
  generated: 'Ask your local operator whether they started and verified the preview. This portal cannot open it or check its health.',
  failed: 'Have your local operator check the first failure before starting a new attempt.',
  canceled: 'Start a new attempt when you are ready.',
  expired: 'Start a new attempt if you still need these site files.',
};
const terminal = new Set(['generated', 'failed', 'canceled', 'expired']);

export default function LocalSiteWizard({ enabled = false, requestAttempt, readAttempt, cancelAttempt }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [theme, setTheme] = useState('obsidian');
  const [receipt, setReceipt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [denied, setDenied] = useState(false);
  const [refreshRequired, setRefreshRequired] = useState(false);
  const request = useRef(null);
  const operation = useRef(false);
  const focusDetails = useRef(false);
  const nameField = useRef(null);
  const focusReceipt = useRef(false);
  const statusRegion = useRef(null);
  const deniedNotice = useRef(null);
  const checkControl = useRef(null);

  useEffect(() => {
    if (!receipt && focusDetails.current) {
      focusDetails.current = false;
      nameField.current?.focus();
    } else if (receipt && focusReceipt.current) {
      focusReceipt.current = false;
      statusRegion.current?.focus();
    }
  }, [receipt]);

  useEffect(() => {
    if (denied) deniedNotice.current?.focus();
  }, [denied]);

  useEffect(() => {
    if (refreshRequired && !busy) checkControl.current?.focus();
  }, [refreshRequired, busy]);

  if (!enabled) return null;

  async function perform(work, kind) {
    if (operation.current || denied) return;
    operation.current = true;
    setBusy(true);
    setError('');
    try {
      const next = await work();
      if (receipt && (next.attemptId !== receipt.attemptId || next.revision < receipt.revision)) {
        throw new Error('wizard_request_changed');
      }
      focusReceipt.current = true;
      setReceipt(next);
      setRefreshRequired(false);
    } catch (failure) {
      if (failure?.message === 'wizard_access_unavailable') {
        request.current = null;
        setReceipt(null);
        setDenied(true);
        setError('This request is unavailable in your session. End the local session and open the wizard with recent owner access.');
      } else if (failure?.message === 'wizard_request_changed') {
        setRefreshRequired(Boolean(receipt));
        setError(receipt
          ? 'This request changed. Check status before trying to cancel it again.'
          : 'The request could not be confirmed. Review the details before trying again.');
      } else {
        setError(kind === 'submit'
          ? 'Could not confirm your request. Retry with the same details to check the same attempt.'
          : 'Could not confirm the latest state. Check status again before making changes.');
        if (receipt) setRefreshRequired(true);
      }
    } finally {
      setBusy(false);
      operation.current = false;
    }
  }

  function submit(event) {
    event.preventDefault();
    if (operation.current || receipt || denied) return;
    const values = { name: name.trim(), description: description.trim(), theme, modules: ['gallery', 'forms'] };
    const identity = JSON.stringify(values);
    if (request.current?.identity !== identity) {
      request.current = { identity, requestId: crypto.randomUUID() };
    }
    void perform(() => requestAttempt({ ...values, requestId: request.current.requestId }), 'submit');
  }

  function startNew() {
    request.current = null;
    focusDetails.current = true;
    setRefreshRequired(false);
    setReceipt(null);
    setError('');
  }

  return (
    <section aria-labelledby="local-site-wizard-title">
      <h1 id="local-site-wizard-title">New site wizard</h1>
      <p>This local pilot uses the Portfolio starter with Gallery and Contact. It does not deploy a site.</p>
      <form onSubmit={submit} aria-busy={busy}>
        <fieldset disabled={busy || Boolean(receipt) || denied}>
          <legend>Site details</legend>
          <div>
            <label htmlFor="wizard-site-name">Site name</label>
            <input id="wizard-site-name" ref={nameField} value={name} onChange={(event) => setName(event.target.value)}
              minLength={3} maxLength={120} required />
          </div>
          <div>
            <label htmlFor="wizard-site-description">Description</label>
            <textarea id="wizard-site-description" value={description}
              onChange={(event) => setDescription(event.target.value)} minLength={10} maxLength={500} required />
          </div>
          <div>
            <label htmlFor="wizard-site-theme">Theme</label>
            <select id="wizard-site-theme" value={theme} onChange={(event) => setTheme(event.target.value)}>
              <option value="obsidian">Obsidian</option>
              <option value="volcanic">Volcano</option>
            </select>
          </div>
          <button type="submit">Request site files</button>
        </fieldset>
      </form>
      {error && <p role="alert" ref={deniedNotice} tabIndex={denied ? -1 : undefined}>{error}</p>}
      <p role="status" ref={statusRegion} tabIndex={-1} aria-atomic="true">
        {busy ? 'Checking the local wizard.' : receipt ? statuses[receipt.status] ?? 'Generation status is unavailable.' : ''}
      </p>
      {receipt && (
        <section aria-labelledby="wizard-attempt">
          <h2 id="wizard-attempt">Your site request</h2>
          <p>Attempt ID: <code>{receipt.attemptId}</code></p>
          <p>{operatorActions[receipt.status]}</p>
          <button ref={checkControl} disabled={busy}
            onClick={() => void perform(() => readAttempt(receipt.attemptId), 'check')}
            type="button">Check status</button>
          {terminal.has(receipt.status) && !refreshRequired && (
            <button disabled={busy} onClick={startNew} type="button">Start a new attempt</button>
          )}
          {receipt.status === 'queued' && (
            <button disabled={busy || refreshRequired} onClick={() => void perform(
              () => cancelAttempt(receipt.attemptId, { expectedRevision: receipt.revision }), 'cancel'
            )} type="button">Cancel request</button>
          )}
        </section>
      )}
    </section>
  );
}
