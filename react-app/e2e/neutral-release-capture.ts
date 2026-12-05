import type { Page } from '@playwright/test';

// Keyboard checks run outside this helper; a neutral comparison should not
// include the focused Skip link. Leave legitimate modal/menu focus intact.
export async function withoutFocusedSkipLink<T>(page: Page, capture: () => Promise<T>): Promise<T> {
  const focused = await page.evaluateHandle(() => {
    const element = document.activeElement;
    if (!(element instanceof HTMLAnchorElement) || !element.matches('.unified-skip-link'))
      return null;
    element.blur();
    return element;
  });
  let failed = false;
  try {
    return await capture();
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    try {
      await focused.evaluate((element) => {
        if (element?.isConnected && document.activeElement === document.body)
          element.focus({ preventScroll: true });
      });
    } catch (error) {
      if (!failed) throw error;
    } finally {
      await focused.dispose().catch(() => {});
    }
  }
}
