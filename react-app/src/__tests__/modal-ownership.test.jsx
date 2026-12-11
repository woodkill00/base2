import ModalOwnership, { acquireModalBackground } from '../components/glass/ModalOwnership';
import { fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { expect, test, vi } from 'vitest';

test('modal owners release out of order and restore authored inertness and stacking', () => {
  const root = document.createElement('div');
  root.style.isolation = 'auto';
  const first = acquireModalBackground(root),
    second = acquireModalBackground(root);
  expect(root.hasAttribute('inert')).toBe(true);
  expect(root.style.isolation).toBe('isolate');
  first();
  first();
  expect(root.hasAttribute('inert')).toBe(true);
  second();
  expect(root.hasAttribute('inert')).toBe(false);
  expect(root.style.isolation).toBe('auto');
  root.setAttribute('inert', '');
  const third = acquireModalBackground(root);
  third();
  expect(root.hasAttribute('inert')).toBe(true);
  expect(root.style.isolation).toBe('auto');
});

function DialogHarness({ active = true, empty = false, onClose, shell = false }) {
  const dialogRef = useRef(null);
  const initialFocusRef = useRef(null);
  const returnFocusRef = useRef(null);
  const dialog = (
    <div ref={dialogRef} role="dialog" aria-label="Test dialog">
      <h2 ref={initialFocusRef} tabIndex={-1}>
        Dialog heading
      </h2>
      {!empty && (
        <>
          <button>First action</button>
          <div inert>
            <button>Inactive action</button>
          </div>
          <button>Last action</button>
        </>
      )}
      <ModalOwnership {...{ dialogRef, initialFocusRef, returnFocusRef, onClose }} />
    </div>
  );
  return (
    <>
      <div className="app-shell-root">
        <button ref={returnFocusRef}>Open dialog</button>
      </div>
      {active && (shell ? <div className="app-shell-root">{dialog}</div> : dialog)}
    </>
  );
}

test('dialog wraps focus in both directions and ignores inert controls', () => {
  const initialClose = vi.fn(),
    latestClose = vi.fn();
  const view = render(<DialogHarness onClose={initialClose} />);
  const heading = screen.getByRole('heading');
  const first = screen.getByRole('button', { name: 'First action' });
  const last = screen.getByRole('button', { name: 'Last action' });
  const opener = screen.getByRole('button', { name: 'Open dialog' });
  expect(document.activeElement).toBe(heading);
  expect(fireEvent.keyDown(document, { key: 'Tab' })).toBe(false);
  expect(document.activeElement).toBe(first);
  expect(fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })).toBe(false);
  expect(document.activeElement).toBe(last);
  expect(fireEvent.keyDown(document, { key: 'Tab' })).toBe(false);
  expect(document.activeElement).toBe(first);
  heading.focus();
  expect(fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })).toBe(false);
  expect(document.activeElement).toBe(last);
  expect(fireEvent.keyDown(document, { key: 'ArrowRight' })).toBe(true);
  opener.focus();
  expect(document.activeElement).toBe(heading);
  view.rerender(<DialogHarness onClose={latestClose} />);
  expect(fireEvent.keyDown(document, { key: 'Escape' })).toBe(false);
  expect(latestClose).toHaveBeenCalledOnce();
  expect(initialClose).not.toHaveBeenCalled();
  view.rerender(<DialogHarness active={false} onClose={latestClose} />);
  expect(document.activeElement).toBe(opener);
  expect(opener.closest('.app-shell-root').hasAttribute('inert')).toBe(false);
});

test('a dialog without interactive controls retains focus without inactivating its own shell', () => {
  render(<DialogHarness empty shell onClose={() => {}} />);
  const dialog = screen.getByRole('dialog');
  expect(dialog.closest('.app-shell-root').hasAttribute('inert')).toBe(false);
  expect(fireEvent.keyDown(document, { key: 'Tab' })).toBe(false);
  expect(document.activeElement).toBe(screen.getByRole('heading'));
});
