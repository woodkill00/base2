import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import VolcanoLayout from '../../components/glass/VolcanoLayout';

const fixture = vi.hoisted(() => ({
  capture: vi.fn(),
  apply: vi.fn(),
  verify: vi.fn(),
  align: vi.fn(),
}));
vi.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ user: null }) }));
vi.mock('../../components/home/HomeFooter', () => ({ default: () => null }));
vi.mock('../../components/home/HomeObsidianNavigation', () => ({
  default: ({ initialMovementEnabled, onMovementEnabledChange }) => (
    <button onClick={() => onMovementEnabledChange(!initialMovementEnabled)}>
      Toggle movement
    </button>
  ),
}));
vi.mock('../../lib/movementMigration', () => ({
  captureMovementAnchor: fixture.capture,
  applyMovementAnchor: fixture.apply,
  verifyMovementAnchor: fixture.verify,
  createMovementBookmark: () => null,
  reusableMovementBookmark: () => false,
  watchMovementBookmark: vi.fn(),
}));
vi.mock('../../lib/scrollTarget', async (load) => ({
  ...(await load()),
  createScrollTarget: (element, inset) => ({
    element,
    align: (node) => fixture.align(node.id, inset()),
  }),
  useScrollTargetHistory: () => false,
}));

let originalUrl, originalState, frames;
function mount() {
  const view = render(
    <MemoryRouter>
      <VolcanoLayout>
        <h1 id="destination">Destination</h1>
      </VolcanoLayout>
    </MemoryRouter>
  );
  return view.container.querySelector('.volcano-layout');
}
function toggle() {
  fireEvent.click(screen.getByRole('button', { name: 'Toggle movement' }));
}
function nextFrame() {
  const [id, callback] = frames.entries().next().value;
  frames.delete(id);
  act(() => callback(0));
}
beforeEach(() => {
  originalUrl = window.location.href;
  originalState = window.history.state;
  window.history.replaceState(null, '', '/');
  frames = new Map();
  let sequence = 0;
  vi.stubGlobal('requestAnimationFrame', (callback) => {
    frames.set(++sequence, callback);
    return sequence;
  });
  vi.stubGlobal('cancelAnimationFrame', (id) => frames.delete(id));
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1280);
  fixture.capture.mockReset().mockReturnValue({ id: 'destination' });
  fixture.apply.mockReset().mockReturnValue({});
  fixture.verify.mockReset().mockReturnValue({ valid: true });
  fixture.align.mockReset();
});
afterEach(() => {
  window.history.replaceState(originalState, '', originalUrl);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test('missing anchor application is invalid and enabling desktop movement returns to side tabs', () => {
  fixture.apply.mockReturnValue(null);
  const shell = mount();
  toggle();
  expect(shell.dataset.movementMigration).toBe('invalid');
  expect(shell.dataset.movementLayout).toBe('off');
  toggle();
  expect(shell.dataset.movementLayout).toBe('sides');
  expect(shell.dataset.movementMigration).toBe('invalid');
  expect(fixture.verify).not.toHaveBeenCalled();
});

test('a history change during application cannot overwrite the outgoing state', () => {
  fixture.apply.mockImplementation(() => {
    window.history.replaceState({ key: 'next' }, '', '/');
    return {};
  });
  const shell = mount();
  toggle();
  expect(shell.dataset.movementMigration).toBe('pending');
  expect(fixture.verify).not.toHaveBeenCalled();
});

test.each([
  [{ fallback: true }, true, 'fallback'],
  [{ clamp: true }, true, 'clamped'],
  [{}, false, 'failed'],
])('publishes the settled anchor outcome %s / %s as %s', (applied, valid, status) => {
  fixture.apply.mockReturnValue(applied);
  fixture.verify.mockReturnValue({ valid });
  const shell = mount();
  toggle();
  expect(shell.dataset.movementMigration).toBe('settling');
  nextFrame();
  nextFrame();
  expect(shell.dataset.movementMigration).toBe(status);
});

test('unstable geometry stops after its bounded observations', () => {
  let sample = 0;
  fixture.verify.mockImplementation(() => ({ valid: true, offset: ++sample }));
  const shell = mount();
  toggle();
  for (let i = 0; i < 32; i++) nextFrame();
  expect(shell.dataset.movementMigration).toBe('unsettled');
  expect(fixture.verify).toHaveBeenCalledTimes(32);
  expect(frames.size).toBe(0);
});

test('a queued frame cannot verify geometry after a native history change', () => {
  const shell = mount();
  toggle();
  window.history.replaceState({ key: 'next' }, '', '/');
  nextFrame();
  expect(fixture.verify).not.toHaveBeenCalled();
  expect(shell.dataset.movementMigration).toBe('settling');
});

test('hash events ignore stale URLs and malformed escapes, then apply the real header inset', () => {
  const shell = mount();
  const header = shell.querySelector('.volcano-header-frame');
  Object.defineProperty(header, 'offsetHeight', { value: 48 });
  window.history.replaceState(null, '', '/#destination');
  window.dispatchEvent(
    new HashChangeEvent('hashchange', { newURL: new URL('/#older', location.href).href })
  );
  expect(fixture.align).not.toHaveBeenCalled();
  window.history.replaceState(null, '', '/#%');
  expect(() =>
    window.dispatchEvent(new HashChangeEvent('hashchange', { newURL: location.href }))
  ).not.toThrow();
  expect(fixture.align).not.toHaveBeenCalled();
  window.history.replaceState(null, '', '/#destination');
  window.dispatchEvent(new HashChangeEvent('hashchange', { newURL: location.href }));
  expect(fixture.align).toHaveBeenCalledExactlyOnceWith('destination', 48);
});
