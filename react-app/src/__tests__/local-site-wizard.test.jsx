import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import { describe, expect, it, vi } from 'vitest';

import LocalSiteWizard from '../pages/LocalSiteWizard';

const attemptId = '8c0a5b14-1f75-49f0-966d-1901f742bf05';
const queued = { attemptId, status: 'queued', revision: 1 };

function fillDetails() {
  fireEvent.change(screen.getByLabelText('Site name'), { target: { value: 'Atlas Studio' } });
  fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A local portfolio.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Request site files' }));
}

describe('LocalSiteWizard', () => {
  it('is not present unless enabled', () => {
    render(<LocalSiteWizard />);
    expect(screen.queryByRole('heading', { name: 'New site wizard' })).toBeNull();
  });

  it('keeps the same request identity during retry and never claims a preview', async () => {
    const requestAttempt = vi.fn()
      .mockRejectedValueOnce(new Error('Offline'))
      .mockResolvedValueOnce({ status: 'generated', attemptId: 'known-id', revision: 2 });
    render(<LocalSiteWizard enabled requestAttempt={requestAttempt} />);
    fireEvent.change(screen.getByLabelText('Site name'), { target: { value: 'Atlas Studio' } });
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A local portfolio.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Request site files' }));
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Request site files' }));
    await screen.findByText('Site files generated. This does not mean a preview is running.');
    expect(requestAttempt).toHaveBeenCalledTimes(2);
    expect(requestAttempt.mock.calls[0][0]).toEqual(requestAttempt.mock.calls[1][0]);
  });

  it('sends the queued revision when canceling', async () => {
    const requestAttempt = vi.fn().mockResolvedValue({ status: 'queued', attemptId: 'known-id', revision: 1 });
    const cancelAttempt = vi.fn().mockResolvedValue({ status: 'canceled', attemptId: 'known-id', revision: 2 });
    render(<LocalSiteWizard enabled requestAttempt={requestAttempt} cancelAttempt={cancelAttempt} />);
    fireEvent.change(screen.getByLabelText('Site name'), { target: { value: 'Atlas Studio' } });
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A local portfolio.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Request site files' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel request' }));
    await waitFor(() => expect(cancelAttempt).toHaveBeenCalledWith('known-id', { expectedRevision: 1 }));
    await screen.findByText('Generation canceled.');
  });
  it('offers an owner-only handoff without linking any supplied preview, and supports a keyboard start-over', async () => {
    const user = userEvent.setup();
    const requestAttempt = vi.fn()
      .mockResolvedValueOnce({ ...queued, status: 'generated', revision: 3,
        previewReady: true, previewUrl: 'https://untrusted.example/preview' })
      .mockResolvedValueOnce(queued);
    const { container } = render(<main><LocalSiteWizard enabled requestAttempt={requestAttempt} /></main>);
    fillDetails();
    await screen.findByText(/This portal cannot open it or check its health/);
    expect(screen.getByText(attemptId)).toBeVisible();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent('untrusted.example');
    expect(screen.getByRole('status')).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Request site files' })).toBeDisabled();
    // Normal tab order from focused confirmation.
    await user.tab();
    expect(screen.getByRole('button', { name: 'Check status' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Start a new attempt' })).toHaveFocus();
    const result = await axe(container);
    expect(result.violations.filter(({ impact }) => ['serious', 'critical'].includes(impact))).toEqual([]);
    await user.keyboard('{Enter}');
    expect(screen.getByLabelText('Site name')).toHaveFocus();
    expect(screen.getByLabelText('Site name')).toHaveValue('Atlas Studio');
    fireEvent.click(screen.getByRole('button', { name: 'Request site files' }));
    await screen.findByText(/Give the attempt ID/);
    expect(requestAttempt.mock.calls[1][0].requestId).not.toBe(requestAttempt.mock.calls[0][0].requestId);
  });

  it('checks current status before another cancellation after a stale request', async () => {
    const requestAttempt = vi.fn().mockResolvedValue(queued);
    const readAttempt = vi.fn().mockResolvedValue({ ...queued, status: 'generating', revision: 2 });
    const cancelAttempt = vi.fn().mockRejectedValue(new Error('wizard_request_changed'));
    render(<LocalSiteWizard enabled requestAttempt={requestAttempt} readAttempt={readAttempt}
      cancelAttempt={cancelAttempt} />);
    fillDetails();
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel request' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Check status before trying to cancel it again.');
    expect(screen.getByRole('button', { name: 'Cancel request' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Check status' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Check status' }));
    await screen.findByText('Generating site files.');
    expect(readAttempt).toHaveBeenCalledWith(attemptId);
    expect(cancelAttempt).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', { name: 'Cancel request' })).not.toBeInTheDocument();
  });

  it('clears previously displayed attempt details when access becomes unavailable', async () => {
    const requestAttempt = vi.fn().mockResolvedValue(queued);
    const readAttempt = vi.fn().mockRejectedValue(new Error('wizard_access_unavailable'));
    render(<LocalSiteWizard enabled requestAttempt={requestAttempt} readAttempt={readAttempt} />);
    fillDetails();
    expect(await screen.findByText(attemptId)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Check status' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('End the local session');
    expect(alert).toHaveFocus();
    expect(screen.queryByText(attemptId)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request site files' })).toBeDisabled();
  });
});
