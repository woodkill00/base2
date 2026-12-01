import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';

import LocalSiteWizard from '../src/pages/LocalSiteWizard.jsx';
import { wizardTransport } from './wizardTransport.js';
import './wizard.css';

function Portal() {
  const [site, setSite] = useState(null);
  const [token, setToken] = useState('');
  const [problem, setProblem] = useState('');
  const tokenField = useRef(null);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/wizard-config.json', { credentials: 'omit', cache: 'no-store', redirect: 'error', signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        const result = await response.json();
        if (!/^[a-z][a-z0-9-]{2,62}$/.test(result?.siteId ?? '')) throw new Error();
        if (!controller.signal.aborted) setSite(result.siteId);
      })
      .catch(() => {
        if (!controller.signal.aborted) setProblem('The local wizard is not available.');
      });
    return () => controller.abort();
  }, []);
  const transport = useMemo(() => site && token ? wizardTransport(site, token) : null, [site, token]);

  function begin(event) {
    event.preventDefault();
    const value = tokenField.current.value.trim();
    tokenField.current.value = '';
    if (!/^[A-Za-z0-9._-]{32,4096}$/.test(value)) {
      setProblem('Enter a valid recent local owner access token.');
      return;
    }
    setProblem('');
    setToken(value);
  }

  return (
    <main>
      {problem && <p role="alert">{problem}</p>}
      {!site && !problem && <p role="status">Checking the local wizard.</p>}
      {site && !transport && (
        <>
          <h1>Base2 local site wizard</h1>
          <p>Use an authorized owner or administrator session for <strong>{site}</strong>.
            The token stays in this tab’s memory and is cleared when you end the session or reload.</p>
          <form onSubmit={begin}>
            <label htmlFor="wizard-owner-token">Recent owner access token</label>
            <input id="wizard-owner-token" ref={tokenField} type="password" autoComplete="off" maxLength={4096} required />
            <button type="submit">Open wizard</button>
          </form>
        </>
      )}
      {transport && (
        <>
          <p>Local site: <strong>{site}</strong>. <button type="button" onClick={() => setToken('')}>End local session</button></p>
          <LocalSiteWizard enabled {...transport} />
        </>
      )}
    </main>
  );
}

createRoot(document.getElementById('root')).render(<Portal />);
