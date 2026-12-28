import type { Page } from '@playwright/test';

/** On a phone the header's links are behind the Menu button: opens it. On wider screens there is nothing to open. */
export async function openMenu(page: Page) {
  const button = page.getByRole('button', { name: 'Menu', exact: true });
  if ((await button.isVisible()) && !(await page.locator('#menu').isVisible())) await button.click();
}
