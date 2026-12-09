const siteID = /^[a-z][a-z0-9-]{2,62}$/;
const attemptID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
const statuses = new Set(['queued', 'generating', 'generated', 'failed', 'canceled', 'expired']);

export function wizardTransport(siteId, bearer, request = globalThis.fetch) {
  if (!siteID.test(siteId) || !/^[A-Za-z0-9._-]{32,4096}$/.test(bearer)) {
    throw new Error('wizard_session_invalid');
  }
  const base = `/site-owner/v1/${siteId}/wizard/attempts`;

  async function send(path, data, expectedAttempt) {
    const response = await request(path, {
      method: data === undefined ? 'GET' : 'POST',
      redirect: 'error',
      credentials: 'omit',
      cache: 'no-store',
      headers: {
        'Authorization': `Bearer ${bearer}`,
        'X-Tenant-Id': siteId,
        ...(data === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      ...(data === undefined ? {} : { body: JSON.stringify(data) }),
    });
    if (!response.ok) {
      if ([401, 403, 404].includes(response.status)) throw new Error('wizard_access_unavailable');
      if (response.status === 409) throw new Error('wizard_request_changed');
      throw new Error('wizard_request_denied');
    }
    const item = await response.json();
    if (!attemptID.test(item?.attemptId ?? '') ||
        (expectedAttempt !== undefined && item.attemptId !== expectedAttempt) ||
        !statuses.has(item?.status) ||
        !Number.isSafeInteger(item?.revision) || item.revision < 1 || item.revision > 2_147_483_647) {
      throw new Error('wizard_receipt_invalid');
    }
    return { attemptId: item.attemptId, status: item.status, revision: item.revision };
  }

  function href(id) {
    if (!attemptID.test(id)) throw new Error('wizard_attempt_invalid');
    return `${base}/${id}`;
  }

  return {
    requestAttempt: (value) => send(base, value),
    readAttempt: (id) => send(href(id), undefined, id),
    cancelAttempt: (id, value) => send(`${href(id)}/cancel`, value, id),
  };
}
