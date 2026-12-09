import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import OwnerSiteHealth from '../pages/OwnerSiteHealth';

const row = (kind, state, extra) => ({ kind, state, action: 'check_evidence', ...extra });
const payload = {
  schema_version: 1,
  checks: [
    row('release', 'healthy', { source: 'release_state' }),
    row('delivery', 'unknown', { source: 'recorded_delivery_attempts' }),
    row('links', 'partial', { affected_routes: ['/public-page'] }),
  ],
};

describe('OwnerSiteHealth', () => {
  it('renders and filters distinct statuses and affected approved routes', async () => {
    render(<OwnerSiteHealth siteKey="a" loadSummary={vi.fn().mockResolvedValue(payload)} />);
    const filter = await screen.findByRole('combobox', { name: 'Filter by status' });
    expect(
      within(screen.getByRole('region', { name: 'Form delivery' })).getByText('Unknown')
    ).toBeVisible();
    expect(screen.getByText('/public-page')).toBeVisible();
    await userEvent.selectOptions(filter, 'healthy');
    expect(screen.queryByRole('region', { name: 'Form delivery' })).not.toBeInTheDocument();
    await userEvent.selectOptions(filter, 'failed');
    expect(screen.getByRole('status')).toHaveTextContent('No checks match');
  });

  it('clears another site’s data and does not leak denial error text', async () => {
    const first = vi.fn().mockResolvedValue(payload);
    const denied = vi.fn().mockRejectedValue({ status: 404, response: 'foo@example.com' });
    const view = render(<OwnerSiteHealth siteKey="a" loadSummary={first} />);
    await screen.findByText('/public-page');
    view.rerender(<OwnerSiteHealth siteKey="b" loadSummary={denied} />);
    expect(screen.queryByText('/public-page')).not.toBeInTheDocument();
    expect(await screen.findByRole('alert')).toHaveTextContent('don’t have access');
    expect(screen.queryByText('foo@example.com')).not.toBeInTheDocument();
  });

  it('lets the owner retry an unavailable read without showing raw errors', async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error('private')).mockResolvedValueOnce(payload);
    render(<OwnerSiteHealth siteKey="a" loadSummary={load} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('/public-page')).toBeVisible();
  });
});
