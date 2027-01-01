// Small stand-ins for three features that browsers from before 2022 lack. GlitchTip showed real visitors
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
})();
