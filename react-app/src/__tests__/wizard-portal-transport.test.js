import { describe, expect, it, vi } from 'vitest';
import { wizardTransport } from '../../local-wizard/wizardTransport.js';

const attempt = '8c0a5b14-1f75-49f0-966d-1901f742bf05';
const bearer = 'a'.repeat(40);

describe('local wizard transport', () => {
  it('uses fixed relative routes with a tenant-bound bearer, no cookie, and no redirect', async () => {
    const req = vi.fn().mockResolvedValue({ ok: true, json: async () =>
      ({ attemptId: attempt, status: 'queued', revision: 1, previewUrl: 'ignored' })
    });
    const transport = wizardTransport('local-pilot', bearer, req);
    const receipt = await transport.cancelAttempt(attempt, { expectedRevision: 1 });
    expect(receipt).toEqual({ attemptId: attempt, status: 'queued', revision: 1 });
    expect(req).toHaveBeenCalledWith(
      `/site-owner/v1/local-pilot/wizard/attempts/${attempt}/cancel`,
      expect.objectContaining({ credentials: 'omit', redirect: 'error', cache: 'no-store',
        headers: expect.objectContaining({ Authorization: `Bearer ${bearer}`, 'X-Tenant-Id': 'local-pilot' }),
      }),
    );
  });

  it('rejects invalid routing identities and error or forged shape without exposing body', async () => {
    expect(() => wizardTransport('https://not-local.test', bearer)).toThrow('wizard_session_invalid');
    const req = vi.fn().mockResolvedValue({ ok: false });
    const t = wizardTransport('local-pilot', bearer, req);
    expect(() => t.readAttempt('../wizard-config.json')).toThrow('wizard_attempt_invalid');
    expect(req).not.toHaveBeenCalled();
    await expect(t.readAttempt(attempt)).rejects.toThrow('wizard_request_denied');
    req.mockResolvedValue({ ok: true, json: async () => ({ attemptId: attempt, status: 'not-approved', revision: 1 }) });
    await expect(t.readAttempt(attempt)).rejects.toThrow('wizard_receipt_invalid');
  });
  it('never substitutes another attempt or passes through preview assertions', async () => {
    const req = vi.fn().mockResolvedValue({ ok: true, json: async () => ({
      attemptId: '4e89517c-d8cf-42f0-80e5-71f9fee58660', status: 'generated', revision: 3,
      previewReady: true, previewUrl: 'https://untrusted.example/preview',
    }) });
    const transport = wizardTransport('local-pilot', bearer, req);
    await expect(transport.readAttempt(attempt)).rejects.toThrow('wizard_receipt_invalid');
    await expect(transport.cancelAttempt(attempt, { expectedRevision: 1 })).rejects.toThrow('wizard_receipt_invalid');
    req.mockResolvedValue({ ok: true, json: async () => ({
      attemptId: attempt, status: 'generated', revision: 3,
      previewReady: true, previewUrl: 'https://untrusted.example/preview',
    }) });
    await expect(transport.readAttempt(attempt)).resolves.toEqual({
      attemptId: attempt, status: 'generated', revision: 3,
    });
  });

  it('uses only fixed status classifications and never displays denied response bodies', async () => {
    const body = vi.fn();
    const req = vi.fn().mockResolvedValue({ ok: false, status: 404, json: body });
    const transport = wizardTransport('local-pilot', bearer, req);
    await expect(transport.readAttempt(attempt)).rejects.toThrow('wizard_access_unavailable');
    req.mockResolvedValue({ ok: false, status: 409, json: body });
    await expect(transport.cancelAttempt(attempt, { expectedRevision: 1 })).rejects.toThrow('wizard_request_changed');
    expect(body).not.toHaveBeenCalled();
  });
});
