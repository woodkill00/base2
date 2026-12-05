import { act, renderHook } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { useEdgeTabPlacement } from '../../components/home/useEdgeTabPlacement';

function fixture() {
  localStorage.removeItem('base2-edge-tab-position-v1-right');
  const open = vi.fn();
  const { result } = renderHook(() => useEdgeTabPlacement('right', open));
  const target = {
    closest: () => ({ getBoundingClientRect: () => ({ top: 0, height: 844 }) }),
    getBoundingClientRect: () => ({
      top: 400,
      bottom: 444,
      left: 346,
      right: 390,
      height: 44,
    }),
    setPointerCapture: vi.fn(),
  };
  const pointer = (event, extra = {}) =>
    act(() =>
      result.current.bindings[event]({
        pointerId: 3,
        pointerType: 'touch',
        button: 0,
        isPrimary: true,
        currentTarget: target,
        clientX: 368,
        clientY: 422,
        ...extra,
      })
    );
  const click = (detail) => {
    const event = { detail, stopPropagation: vi.fn(), preventDefault: vi.fn() };
    act(() => result.current.bindings.onClickCapture(event));
    if (!event.defaultPrevented && !event.preventDefault.mock.calls.length) open();
  };
  return { open, pointer, click, result };
}

describe('edge tab touch activation', () => {
  test('a completed tap opens without a click and ignores a subsequent synthesized click', () => {
    const { open, pointer, click } = fixture();
    pointer('onPointerDown');
    pointer('onPointerUp');
    expect(open).toHaveBeenCalledTimes(1);
    click(1);
    expect(open).toHaveBeenCalledTimes(1);
    click(0);
    expect(open).toHaveBeenCalledTimes(2);
  });

  test('drag, horizontal swipe, out-of-bounds release and cancel do not open', () => {
    const { open, pointer, click, result } = fixture();
    pointer('onPointerDown');
    pointer('onPointerMove', { clientY: 552 });
    pointer('onPointerUp', { clientY: 552 });
    expect(result.current.position).toBeGreaterThan(0.6);
    click(1);

    pointer('onPointerDown');
    pointer('onPointerMove', { clientX: 385 });
    pointer('onPointerUp');
    click(1);

    pointer('onPointerDown', { clientX: 388 });
    pointer('onPointerUp', { clientX: 391 });
    click(1);

    pointer('onPointerDown');
    pointer('onPointerCancel');
    pointer('onPointerUp');
    expect(open).not.toHaveBeenCalled();
  });

  test('mouse keeps native clicking; a second physical tap is a separate action', () => {
    const { open, pointer, click } = fixture();
    pointer('onPointerDown', { pointerType: 'mouse' });
    pointer('onPointerUp', { pointerType: 'mouse' });
    expect(open).not.toHaveBeenCalled();
    click(1);
    for (const pointerId of [4, 5]) {
      pointer('onPointerDown', { pointerId });
      pointer('onPointerUp', { pointerId });
    }
    expect(open).toHaveBeenCalledTimes(3);
  });
});
