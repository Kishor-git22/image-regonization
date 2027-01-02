import { API } from './api.mjs';
import { mockLive } from './live';
import { tapHeight } from './tap';
import { expect, type Page, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

// Small links on a touch screen, and the arrow of the museum list: both reported by the AI testers (#447).
test.use({ hasTouch: true, isMobile: true });

const KPI = readFileSync(new URL('./kpi-fixture.json', import.meta.url), 'utf8');
const PICTURE = '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900"/>';

async function open(page: Page, path: string) {
  await page.route(/^https:\/\/(images\.metmuseum\.org|kishor-git22\.github\.io)\//, (route) => route.fulfill({ contentType: 'image/svg+xml', body: PICTURE }));
  await page.route(`${API}/**`, (route) => route.abort());
  await mockLive(page);
  await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: KPI }));
  await page.goto(path);
}

const SMALL: [string, string[]][] = [
  ['/#download', ['.brand', '.github', '#android-scan', '#android-download']],
  ['/#catalogue', ['.kind >> nth=0']],
  ['/#updates', ['.pick label >> nth=0', '.release > a >> nth=0', '.all-releases a']],
  ['/dashboard', ['.jump a >> nth=0', '.row-head > a >> nth=0', '.pick label >> nth=0', '.more summary >> nth=0']],
  ['/models', ['.pick label >> nth=0', '.more summary >> nth=0']],
];

for (const width of [320, 390, 768, 1440]) {
  test(`small links are at least 44 pixels high to a finger, ${width} wide`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    for (const [path, targets] of SMALL) {
      await page.goto('about:blank');
      await open(page, path);
      for (const name of targets) {
        const target = page.locator(name);
        await expect(target, `${path} ${name}`).toBeVisible();
        expect(await tapHeight(target), `${path} ${name}`).toBeGreaterThanOrEqual(43); // whole pixels inside 44
        // A switch is tapped anywhere along its words.
        if (name.startsWith('.pick')) for (const across of [0.1, 0.9]) expect(await tapHeight(target, across), `${path} ${name} at ${across}`).toBeGreaterThanOrEqual(43);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${path} sideways`).toBeLessThanOrEqual(0);
    }
    await open(page, '/#catalogue');
    await page.locator('#grid .card').first().click();
    expect(await tapHeight(page.locator('#viewer-page')), 'the link to the museum').toBeGreaterThanOrEqual(43);
  });
}

for (const forcedColors of ['none', 'active'] as const) {
  test(`the museum list shows an arrow, clear of its edge, with forced colours ${forcedColors}`, async ({ page }) => {
    await page.emulateMedia({ forcedColors });
    await open(page, '/#catalogue');
    const list = page.locator('#museum');
    await expect(list).toBeVisible();
    // Look at the picture itself: the columns of the right end, between the borders, that hold something dark or light.
    const shot = (await list.screenshot()).toString('base64');
    const ink = await page.evaluate(async (data) => {
      const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
      const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/png' }));
      const canvas = new OffscreenCanvas(bitmap.width, bitmap.height).getContext('2d')!;
      canvas.drawImage(bitmap, 0, 0);
      const scale = bitmap.height / document.querySelector('#museum')!.getBoundingClientRect().height;
      const middle = Math.round(bitmap.height / 2);
      const reach = Math.round(5 * scale);
      const light = (x: number, y: number) => canvas.getImageData(x, y, 1, 1).data.slice(0, 3).reduce((sum, c) => sum + c, 0) / 3;
      const columns: number[] = [];
      for (let right = Math.round(6 * scale); right < 42 * scale; right += 1) {
        const x = bitmap.width - right;
        const paper = light(x, middle - 2 * reach);
        for (let y = middle - reach; y <= middle + reach; y += 1) {
          if (Math.abs(light(x, y) - paper) > 120) {
            columns.push(right / scale);
            break;
          }
        }
      }
      return columns;
    }, shot);
    expect(ink.length).toBeGreaterThan(0);
    expect(Math.min(...ink)).toBeGreaterThanOrEqual(16);
    expect(Math.max(...ink)).toBeLessThanOrEqual(32);
  });
}
