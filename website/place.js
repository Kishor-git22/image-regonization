// Keeps the reader's place on every page: a refresh, or Back, shows what was open, chosen and scrolled to.
// It is kept in this tab's history (history.state), one place per address: never in a cookie or storage,
// never sent anywhere, and gone when the tab is closed. Keys and photos are never kept here.
'use strict';

const place = (() => {
  const SETTLE_MS = 10_000; // a page that is still loading grows: keep aiming for this long
  let goal = null; // the scroll position being returned to, or null
  let aimed = 0; // how far down the page the last aim could get
  let tall = 0; // how tall the page was then
  let settled;
  let scrolled;

  /** What was kept for the address that is open now. */
  function kept() {
    const all = history.state && history.state.place;
    return all && typeof all === 'object' ? all : {};
  }

  function keep(name, value) {
    try {
      history.replaceState({ ...history.state, place: { ...kept(), [name]: value } }, '');
    } catch {
      // Browsers limit how often this may be called: the place is only a little older then.
    }
  }

  const keepScroll = () => goal === null && keep('y', Math.round(window.scrollY));

  function arrive() {
    clearTimeout(settled);
    goal = null;
  }

  function aim() {
    if (goal === null) return;
    window.scrollTo({ top: goal, behavior: 'instant' });
    aimed = window.scrollY;
    tall = document.documentElement.scrollHeight;
  }

  /** Scrolls to where the reader was at this address, also while its content is still arriving; else to the top. */
  function back() {
    clearTimeout(scrolled);
    arrive();
    const { y } = kept();
    if (Number.isFinite(y) && y > 0) {
      goal = y;
      settled = setTimeout(arrive, SETTLE_MS);
      aim();
    } else {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  }

  // Fields marked data-keep: dates, choices and searches. A key or password field must never have it.
  const fields = [...document.querySelectorAll('[data-keep]')];
  const nameOf = (field) => `field:${field.id || field.name}`;

  function keepField(field) {
    if (field.type !== 'radio' || field.checked) keep(nameOf(field), field.value);
  }

  for (const field of fields) {
    const value = kept()[nameOf(field)];
    if (typeof value === 'string') {
      if (field.type === 'radio') field.checked = field.value === value;
      else field.value = value;
    }
    field.addEventListener('change', () => keepField(field));
    if (field.type === 'search') field.addEventListener('input', () => keepField(field));
  }

  history.scrollRestoration = 'manual'; // the browser gives up when the content arrives late
  window.addEventListener(
    'scroll',
    () => {
      if (goal !== null && Math.abs(window.scrollY - aimed) > 1) {
        // With the page's height unchanged, the reader moved it, perhaps with the scrollbar or a screen reader.
        // Otherwise the browser did, because content arrived above: go back to the place.
        if (document.documentElement.scrollHeight === tall) arrive();
        else aim();
      }
      clearTimeout(scrolled);
      scrolled = setTimeout(keepScroll, 150);
    },
    { passive: true },
  );
  window.addEventListener('pagehide', keepScroll);
  // Another address is open now: a scroll still waiting to be kept belongs to the one before.
  for (const event of ['popstate', 'hashchange']) window.addEventListener(event, () => clearTimeout(scrolled));
  // The reader takes over: stop aiming.
  for (const event of ['wheel', 'touchstart', 'pointerdown', 'keydown']) window.addEventListener(event, arrive, { passive: true });
  // The phone menu: a link to another part of the same page leaves it open, so close it here.
  const menu = document.getElementById('menu');
  menu?.addEventListener('click', (event) => event.target.closest('a') && menu.hidePopover?.());
  matchMedia('(max-width: 640px)').addEventListener('change', () => menu?.hidePopover?.()); // turned sideways: a row again
  // A skip link moves the focus only: as an address of its own it would lose what is kept for this one.
  for (const link of document.querySelectorAll('.skip')) {
    link.addEventListener('click', (event) => {
      event.preventDefault();
      document.querySelector(link.hash).focus();
    });
  }
  const grown = new ResizeObserver(aim);
  grown.observe(document.documentElement);
  grown.observe(document.body);
  if (kept().y > 0) back();

  return { kept, keep, back, keepFields: () => fields.forEach(keepField) };
})();
