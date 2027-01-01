// The small "i" beside the figures, graphs, columns and rows whose name does not explain itself: what
// it means, in short, on hover, tap or keyboard focus. Axes explain themselves on hover too (data-tell).
'use strict';

/** Safari before 15.4 doesn't know :focus-visible, and a selector it doesn't know is an error. */
const KEYBOARD_FOCUS = CSS.supports('selector(:focus-visible)') ? ':focus-visible' : ':focus';

/** A tile, column or row with one of these names gets its "i". Names that are clear already stay out. */
const MEANS = new Map(
  Object.entries({
    // Live today
    Matched: 'Share of today’s scans answered with one artwork. Higher is better.',
    'Median scan': 'The middle scan time today: half the scans were faster, half slower. Lower is better.',
    'Slowest 5% (p95)': '95 of every 100 scans today finished within this time. Lower is better.',
    // Server status
    'Right now': 'Whether the ArtLens server answered the last check. The app and the web scanner need it to recognise artworks.',
    Uptime: 'Share of the time the server could be reached. 100% means always.',
    // Latest figures
    'Artworks it knows': 'How many artworks ArtLens could recognise in the last test, from The Met and the Art Institute of Chicago. The Artworks page lists them.',
    'Recognised (recall)': 'Share of photos of artworks in ArtLens, in the last test, where the right one was found. Higher is better.',
    'Wrong matches, last test': 'How often the last test named the wrong artwork. 0 is best.',
    'Scan time on a phone (median)': 'The middle time of the last phone scans, measured on the server, without the upload. Half were faster, half slower.',
    // Quality checks
    'Automated runs passed': 'Every change to ArtLens is checked automatically before it goes live. One run is one round of all the checks.',
    'Test suite runs passed': 'A suite is a group of automated tests, such as those for the server or the phone app. Each suite counts once for every recent run. The website\'s tests are counted under Playwright.',
    'Playwright runs passed': 'Playwright opens the website in a real browser, at computer and phone size, and checks that the pages work. It runs when the website changes, and after every merge.',
    'Security scan runs passed': 'Scans for leaked passwords, unsafe code and parts with known security flaws. Each scan counts once for every recent run.',
    // Photo types
    Screen: 'The artwork photographed from a screen, with glare and colour changes.',
    Cluttered: 'The whole artwork, small in a busy scene.',
    'Old camera': 'A poor photo, as an old or cheap camera takes.',
    // Model results
    Recognised: 'Share of test photos where the right artwork was found, as a firm match or as a suggestion. Higher is better.',
    'Wrong matches': 'How often the test named the wrong artwork. 0 is best.',
    'Scan time (median)': 'The middle scan time: half the scans were faster, half slower. Compare it only between these models.',
    'Against ArtLens Logic': 'Whether it recognises more or fewer photos than the model in use, beyond what luck explains.',
    'Never trained on': 'Photos recognised of artworks the model never saw in training.',
    'Firm matches': 'Share of photos answered with one sure, right artwork instead of a suggestion.',
    'Wrong on unknown artworks': 'Photos of artworks that are not in ArtLens but still got a match. 0 is best.',
    'Photos gained': 'Photos this model recognises and the model in use misses.',
    'Photos lost': 'Photos this model misses and the model in use recognises.',
    'Luck alone would do this': 'How often chance alone gives a difference this big. Under 5% counts as a clear difference.',
    // Training
    'Started from': 'The ready-made model this one was trained from.',
    Rounds: 'How many times the training went through all its pictures.',
    'Last loss': 'The training error after the last round. Lower is better, but only between models with the same settings.',
    // Scan times per model
    'All (median)': 'The middle time of all photos: half were faster, half slower.',
    'All (slowest 5%)': '95 of every 100 photos finished within this time.',
    'Answered by the quick check': 'Photos the AI model was sure about, so the slower steps were skipped.',
    Average: 'All scan times added up and divided by the number of photos. A few slow scans push it up. Lower is better.',
    Median: 'The middle scan time: half the scans were faster, half slower. Lower is better.',
    'Slowest 5%': '95 of every 100 scans finished within this time. The other 5 took longer. Lower is better.',
    'Recognised photos': 'Photos where the right artwork was found, as a firm match or as a suggestion.',
    'Not recognised': 'Photos with no answer or a wrong one. Photos of artworks that are not in ArtLens count here too.',
    'AI model': 'The model turns the photo into numbers that can be compared.',
    'Quick check': 'Answers at once when the model is sure of one artwork.',
    'Find details': 'Finds small details in the photo, such as corners and patterns.',
    Shortlist: 'Picks the artworks most like the photo.',
    'AI zoom check': 'The AI model also compares the photo with close-ups of every artwork.',
    'Wider search': 'A second, longer search for well-lit photos with no sure answer yet.',
    'Narrow down': 'A fast first pass that drops unlikely artworks.',
    'Compare shapes': 'Checks that the details line up with the artwork.',
    'Zoomed search': 'Searches again with the middle of the photo enlarged.',
    'Retry, better light': 'Tries again with the light in the photo evened out.',
    'Retry, low detail': 'Tries again with small pictures, for photos with little detail.',
    'Retry, steep angle': 'Tries again as if the photo was taken from far to the side.',
  }),
);

/** The "i" itself. A screen reader hears the meaning as the button's name. */
function info(name, text) {
  const button = html('button', undefined, 'info');
  button.type = 'button';
  button.setAttribute('aria-label', `${name}: ${text}`);
  button.dataset.tell = text;
  return button;
}

/** Puts the "i" for `name` at the end of `box`, when the name has a meaning. */
function explain(box, name, text = MEANS.get(name)) {
  if (!text) return;
  const button = info(name, text);
  // The last word and the "i" wrap together, so the "i" never starts a line alone.
  const words = box.lastChild;
  const keep = html('span', undefined, 'keep');
  keep.append(words.nodeType === Node.TEXT_NODE ? words.splitText(words.data.lastIndexOf(' ') + 1) : words, button);
  box.append(keep);
}

/** The "i" beside a panel's title, replacing the one from the last drawing. */
function explainPanel(box, text) {
  const title = box.closest('.chart-card')?.querySelector('h3, h4');
  if (!title) return;
  if (title.nextElementSibling?.matches('.info')) title.nextElementSibling.remove();
  title.after(info(title.textContent, text));
}

// One bubble for the whole page. Its text is already in the button's name, so it is hidden from screen readers.
const bubble = document.createElement('div');
bubble.className = 'bubble';
bubble.hidden = true;
bubble.setAttribute('aria-hidden', 'true');
let told = null; // what the bubble is about
let leaving;

function tell(target, event) {
  clearTimeout(leaving);
  told = target;
  bubble.textContent = target.dataset.tell;
  if (!bubble.isConnected) document.body.append(bubble);
  bubble.hidden = false;
  const box = target.matches('.info') ? target.getBoundingClientRect() : { left: event.clientX, top: event.clientY, bottom: event.clientY + 12 };
  const below = box.bottom + 6;
  const top = below + bubble.offsetHeight > window.innerHeight ? box.top - bubble.offsetHeight - 6 : below;
  bubble.style.top = `${Math.max(4, top)}px`;
  bubble.style.left = `${Math.max(8, Math.min(box.left - 8, document.documentElement.clientWidth - bubble.offsetWidth - 8))}px`;
}

function hush() {
  clearTimeout(leaving);
  told = null;
  bubble.hidden = true;
}

document.addEventListener('pointerover', (event) => {
  const target = event.target.closest('[data-tell]');
  if (target) tell(target, event);
  else if (event.target === bubble) clearTimeout(leaving);
  // A moment to move onto the bubble; the keyboard's own bubble stays.
  else if (told && !told.matches(KEYBOARD_FOCUS)) {
    clearTimeout(leaving);
    leaving = setTimeout(hush, 150);
  }
});
document.documentElement.addEventListener('pointerleave', (event) => {
  if (event.pointerType === 'mouse') hush(); // a finger leaves at the end of every tap
});
document.addEventListener('focusin', (event) => {
  if (event.target.matches('.info')) tell(event.target);
});
document.addEventListener('focusout', hush);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') hush();
});
window.addEventListener('scroll', () => {
  const box = told?.isConnected && told.matches('.info') && told.getBoundingClientRect();
  // Gone from view also means behind the header, which stays at the top on a wide screen.
  const top = Math.max(0, document.querySelector('.board-bar').getBoundingClientRect().bottom);
  if (box && box.bottom > top && box.top < window.innerHeight) tell(told);
  else hush();
}, { passive: true, capture: true });
