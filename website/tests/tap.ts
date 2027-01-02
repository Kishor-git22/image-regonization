import type { Locator } from '@playwright/test';

/** How many pixels in a row, up and down from its middle, belong to this link or button, `across` (0 to 1) its width. */
export const tapHeight = (target: Locator, across = 0.5) =>
  target.evaluate((node, across) => {
    node.scrollIntoView({ block: 'center', behavior: 'instant' });
    const box = node.getBoundingClientRect();
    const x = box.x + box.width * across;
    const middle = box.y + box.height / 2;
    const hit = (y: number) => node.contains(document.elementFromPoint(x, y));
    let [up, down] = [0, 0];
    while (up < 60 && hit(middle - up - 1)) up += 1;
    while (down < 60 && hit(middle + down + 1)) down += 1;
    return up + down + 1;
  }, across);
