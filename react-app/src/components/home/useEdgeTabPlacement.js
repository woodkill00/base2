import { useRef, useState } from 'react';

const CENTER = 0.5;
const STEP = 0.05;
const DRAG_THRESHOLD = 8;
const clamp = (value) => Math.max(0, Math.min(1, value));

export function useEdgeTabPlacement(side, onTouchTap) {
  const key = `base2-edge-tab-position-v1-${side}`;
  const [position, setPosition] = useState(() => {
    try {
      const saved = window.localStorage.getItem(key);
      const value = saved === null || saved === '' ? NaN : Number(saved);
      return Number.isFinite(value) && value >= 0 && value <= 1 ? value : CENTER;
    } catch {
      return CENTER;
    }
  });
  const active = useRef(null);
  const suppressPointerClick = useRef(false);

  function save(value) {
    setPosition(value);
    try {
      window.localStorage.setItem(key, String(value));
    } catch {
      // Moving the tab still works when a browser disables storage.
    }
  }

  function onPointerDown(event) {
    if (event.button !== 0 || event.isPrimary === false || active.current) return;
    const layer = event.currentTarget.closest('.home-obsidian-nav-layer');
    if (!layer) return;
    const viewport = layer.getBoundingClientRect();
    const button = event.currentTarget.getBoundingClientRect();
    if (viewport.height <= 0) return;
    suppressPointerClick.current = false;
    active.current = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      height: viewport.height,
      center: (button.top + button.height / 2 - viewport.top) / viewport.height,
      prior: position,
      moved: false,
      exceededTapSlop: false,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function pointerPosition(event, drag) {
    return clamp(drag.center + (event.clientY - drag.y) / drag.height);
  }

  function onPointerMove(event) {
    const drag = active.current;
    if (!drag || drag.id !== event.pointerId) return;
    const vertical = Math.abs(event.clientY - drag.y);
    const horizontal = Math.abs(event.clientX - drag.x);
    if (Math.max(vertical, horizontal) >= DRAG_THRESHOLD) drag.exceededTapSlop = true;
    if (!drag.moved) {
      if (vertical < DRAG_THRESHOLD || vertical < horizontal) return;
      drag.moved = true;
    }
    setPosition(pointerPosition(event, drag));
  }

  function onPointerUp(event) {
    const drag = active.current;
    if (!drag || drag.id !== event.pointerId) return;
    active.current = null;
    if (drag.moved) {
      suppressPointerClick.current = true;
      save(pointerPosition(event, drag));
      return;
    }
    if (event.pointerType !== 'touch') return;
    // Chromium can omit the synthesized click on the first touch after a resize.
    // Activate a stationary touch release inside the button, at most once.
    suppressPointerClick.current = true;
    if (
      drag.exceededTapSlop ||
      Math.max(Math.abs(event.clientX - drag.x), Math.abs(event.clientY - drag.y)) >= DRAG_THRESHOLD
    )
      return;
    const rect = event.currentTarget.getBoundingClientRect();
    if (
      event.clientX < rect.left ||
      event.clientX >= rect.right ||
      event.clientY < rect.top ||
      event.clientY >= rect.bottom
    )
      return;
    onTouchTap();
  }

  function cancel(event) {
    const drag = active.current;
    if (!drag || drag.id !== event.pointerId) return;
    active.current = null;
    if (drag.moved) setPosition(drag.prior);
  }

  function move(step) {
    save(step === 0 ? CENTER : clamp(Math.round((position + step * STEP) * 100) / 100));
  }

  return {
    position,
    move,
    bindings: {
      onPointerDown,
      onPointerMove,
      onPointerUp,
      onPointerCancel: cancel,
      onLostPointerCapture: cancel,
      onClickCapture(event) {
        if (suppressPointerClick.current && event.detail !== 0) {
          suppressPointerClick.current = false;
          event.stopPropagation();
          event.preventDefault();
        }
      },
      onKeyDown(event) {
        if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || active.current)
          return;
        let step;
        if (event.key === 'Home') step = 0;
        else if (event.key === 'ArrowUp') step = -1;
        else if (event.key === 'ArrowDown') step = 1;
        else return;
        event.preventDefault();
        move(step);
      },
    },
  };
}
