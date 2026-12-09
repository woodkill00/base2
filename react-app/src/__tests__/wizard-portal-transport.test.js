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
});
