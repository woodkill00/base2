import React, { useRef, useState } from 'react';

const statuses = {
  queued: 'Request queued. A local runner has not started yet.',
  generating: 'Generating site files.',
  generated: 'Site files generated. This does not mean a preview is running.',
  failed: 'Generation failed. Check the local operator log before starting a new attempt.',
  canceled: 'Generation canceled.',
  expired: 'This generation request expired.',
};

export default function LocalSiteWizard({ enabled = false, requestAttempt, readAttempt, cancelAttempt }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [theme, setTheme] = useState('obsidian');
  const [receipt, setReceipt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const request = useRef(null);
  const operation = useRef(false);

  if (!enabled) return null;

  async function perform(work) {
    if (operation.current) return;
    operation.current = true;
    setBusy(true);
    setError('');
    try {
      setReceipt(await work());
    } catch {
      setError('The local wizard could not complete this request. Check your access and retry.');
    } finally {
      setBusy(false);
      operation.current = false;
    }
  }

  function submit(event) {
    event.preventDefault();
    if (operation.current) return;
    const values = { name: name.trim(), description: description.trim(), theme, modules: ['gallery', 'forms'] };
    const identity = JSON.stringify(values);
    if (request.current?.identity !== identity) {
      request.current = { identity, requestId: crypto.randomUUID() };
    }
    void perform(() => requestAttempt({ ...values, requestId: request.current.requestId }));
  }

  return (
    <section aria-labelledby="local-site-wizard-title">
      <h1 id="local-site-wizard-title">New site wizard</h1>
      <p>This local pilot uses the Portfolio starter with Gallery and Contact. It does not deploy a site.</p>
      <form onSubmit={submit}>
        <fieldset disabled={busy}>
          <legend>Site details</legend>
          <div>
            <label htmlFor="wizard-site-name">Site name</label>
            <input id="wizard-site-name" value={name} onChange={(event) => setName(event.target.value)}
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
      {error && <p role="alert">{error}</p>}
      {receipt && (
        <div>
          <p role="status">{statuses[receipt.status] ?? 'Generation status is unavailable.'}</p>
          <button disabled={busy} onClick={() => void perform(() => readAttempt(receipt.attemptId))}
            type="button">Check status</button>
          {['generated', 'failed', 'canceled', 'expired'].includes(receipt.status) && (
            <button disabled={busy} onClick={() => { request.current = null; setReceipt(null); setError(''); }}
              type="button">Start a new attempt</button>
          )}
          {receipt.status === 'queued' && (
            <button disabled={busy} onClick={() => void perform(
              () => cancelAttempt(receipt.attemptId, { expectedRevision: receipt.revision })
            )} type="button">Cancel request</button>
          )}
        </div>
      )}
    </section>
  );
}
