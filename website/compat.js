// Small stand-ins for four features that browsers from before 2022 lack. GlitchTip showed real visitors
// whose browser had no Array.prototype.at, which stopped the dashboard's charts.
// Loaded first on every page. A browser that has a feature keeps its own.
'use strict';

(() => {
  const add = (target, name, value) => {
    if (!(name in target)) Object.defineProperty(target, name, { value, writable: true, configurable: true });
  };

  // Chrome 92, Safari 15.4
  add(Array.prototype, 'at', function at(index) {
    const place = Math.trunc(index) || 0;
    return this[place < 0 ? this.length + place : place];
  });

  // Chrome 93, Safari 15.4
  add(Object, 'hasOwn', (object, key) => Object.prototype.hasOwnProperty.call(object, key));

  // Chrome 103, Safari 16. The oldest browsers ignore the reason and say AbortError; no page reads it.
  add(AbortSignal, 'timeout', (ms) => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException('The operation timed out.', 'TimeoutError')), ms);
    return controller.signal;
  });

  // Chrome 92, Safari 15.4. A random (version 4) ID. Missing on http pages too, in every browser.
  add(crypto, 'randomUUID', () => {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
  });
})();
