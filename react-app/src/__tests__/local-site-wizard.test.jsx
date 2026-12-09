import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import LocalSiteWizard from '../pages/LocalSiteWizard';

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
});
