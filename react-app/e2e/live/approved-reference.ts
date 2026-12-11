import { captureScrollportExtent } from '../scroll-target';
import { expect, type Page, type TestInfo } from '@playwright/test';

// Same deterministic state as the approved local references. Mocked API responses
// test deployed design assets, NOT backend health.
export async function assertApprovedReference(page: Page, origin: string, width: number, info?: TestInfo) {
  const visualExpect = info ? expect.soft : expect;
  await page.setViewportSize({ width, height: 900 });
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname.startsWith('/api/'))
      return route.fulfill({ status: 503, json: { detail: 'Visual fixture unavailable' } });
    return route.continue();
  });
  await page.goto(`${origin}/`);
  await page.evaluate(() => document.fonts.ready);
  await page.addStyleTag({
    content:
      '*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}',
  });
  await expect(page.locator('.gradient-background')).toHaveCount(1);
  await expect(page.getByTestId('base2-obsidian-navigation')).toHaveAttribute(
    'data-active-palette',
    'volcanic'
  );
  await expect(page.locator('.unified-layout')).toHaveCount(0);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByTestId('manifest-home-hero')).toHaveCSS('opacity', '1');
  // This immutable reference includes the closed left tab's visible focus ring.
  // Exercise it explicitly without bringing back startup autofocus.
  const leftToggle = page.getByTestId('base2-left-menu-toggle');
  await expect(leftToggle).not.toBeFocused();
  await leftToggle.focus();
  try {
    await expect(leftToggle).toBeFocused();
    expect(await leftToggle.evaluate((element) => element.matches(':focus-visible'))).toBe(true);
    await visualExpect(page).toHaveScreenshot(`volcano-${width}-home.png`, { animations: 'disabled' });
  } finally {
    await leftToggle.blur();
  }
  if (info) await captureScrollportExtent(page, info, 'volcano-home', 0);
  await leftToggle.click();
  await expect(page.getByTestId('base2-left-command-menu')).toHaveAttribute('aria-hidden', 'false');
  await visualExpect(page).toHaveScreenshot(`volcano-${width}-left.png`, { animations: 'disabled' });
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('base2-left-command-menu')).toHaveAttribute('aria-hidden', 'true');
  await page.getByTestId('base2-right-utility-toggle').click();
  await expect(page.getByTestId('base2-right-utility-icons')).toBeVisible();
  await visualExpect(page).toHaveScreenshot(`volcano-${width}-right.png`, { animations: 'disabled' });
  await page.getByTestId('base2-right-utility-toggle').click();
  await page.keyboard.press('Control+k');
  const commandPalette = page.getByRole('dialog', { name: 'Base2 command palette' });
  await expect(commandPalette).toBeVisible();
  if (width === 390) {
    // The approved compact image includes this hover treatment. The previous
    // click no longer places the pointer here now that the edge tab moves.
    const featureItem = commandPalette.getByRole('menuitem', { name: /Review Base2 features/ });
    await featureItem.hover();
    expect(await featureItem.evaluate((element) => element.matches(':hover'))).toBe(true);
  }
  await visualExpect(page).toHaveScreenshot(`volcano-${width}-palette.png`, { animations: 'disabled' });
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
}
