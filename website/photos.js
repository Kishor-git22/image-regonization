// The owner's review of photos visitors chose to send (#494), on the team dashboard. Only a team key
// marked for it gets an answer; for every other key the section stays hidden.
// Loaded before team.js and uses its helpers. Photos are shown from memory only, never stored.
'use strict';

const REASONS = {
  not_in_catalogue: 'Not in the catalogue',
  blurry: 'Blurry',
  dark: 'Too dark',
  glare: 'Glare',
  too_far: 'Too far away',
  other: 'Other',
};
const PHOTOS_A_PAGE = 12;
let photosFrom = 0; // how many photos come before the page shown
const pictures = new Map(); // the photos on screen: id -> blob URL

/** Keep only these photos in memory; none after signing out. */
function keepPictures(ids = []) {
  for (const [id, url] of pictures) {
    if (ids.includes(id)) continue;
    URL.revokeObjectURL(url);
    pictures.delete(id);
  }
}

function clearPhotos() {
  keepPictures();
  $('photos').replaceChildren();
  $('photo-review').hidden = true;
  photosFrom = 0;
}

function turnPhotos(from) {
  const before = photosFrom;
  photosFrom = Math.max(0, from);
  for (const id of ['photo-back', 'photo-next']) $(id).disabled = true; // showPhotos sets them again
  return load(async () => {
    try {
      await showPhotos();
    } catch (error) {
      if (!(error instanceof Stale)) {
        photosFrom = before; // the page shown is still the old one
        $('photo-back').disabled = before === 0;
        $('photo-next').disabled = false;
      }
      throw error;
    }
    $('photo-count').focus();
  });
}

const day = (value) => new Date(`${value}T00:00:00Z`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

async function showPhotos() {
  let body;
  try {
    body = await team(`/v1/team/photos?show=${encodeURIComponent($('photo-show').value)}&skip=${photosFrom}&limit=${PHOTOS_A_PAGE}`, 'photos');
  } catch (error) {
    // Not the owner's key, or a server without this yet: the rest of the dashboard works as before.
    if (error.status !== 403 && error.status !== 404) throw error;
    clearPhotos();
    return;
  }
  const photos = body.photos || [];
  if (!photos.length && photosFrom) {
    photosFrom = Math.max(0, photosFrom - PHOTOS_A_PAGE); // the last one on this page was sorted or deleted
    return showPhotos();
  }
  const matching = body.matching ?? photos.length;
  $('photo-pages').hidden = matching <= PHOTOS_A_PAGE;
  $('photo-range').textContent = `${photosFrom + 1}–${photosFrom + photos.length} of ${matching}`;
  $('photo-back').disabled = photosFrom === 0;
  $('photo-next').disabled = photosFrom + photos.length >= matching;
  keepPictures(photos.map((photo) => photo.id));
  $('photo-review').hidden = false;
  $('photo-count').textContent = body.total ? `${body.total} stored, ${body.to_sort} to sort.` : 'No photos yet.';
  for (const option of $('photo-show').options) {
    if (Object.hasOwn(REASONS, option.value)) option.textContent = `${REASONS[option.value]} (${body.reasons?.[option.value] ?? 0})`;
  }
  $('photos').replaceChildren(...photos.map(photoCard));
  await Promise.all(photos.map(loadPicture));
  return undefined;
}

function photoCard(photo) {
  const card = document.createElement('li');
  card.dataset.photo = photo.id;
  const name = photo.title || 'Name not known';
  const image = document.createElement('img');
  image.alt = `A visitor's photo: ${name}`;
  const title = document.createElement('b');
  title.textContent = name;
  const dates = document.createElement('p');
  dates.className = 'hint';
  dates.textContent = `Sent ${day(photo.received)}. Deleted on ${day(photo.delete_on)}.`;

  const label = document.createElement('label');
  label.textContent = 'Why it failed ';
  const select = document.createElement('select');
  select.append(new Option('Choose…', ''), ...Object.entries(REASONS).map(([value, text]) => new Option(text, value)));
  select.value = photo.reason || '';
  select.options[0].disabled = true;
  label.append(select);
  // Saved with a button: on some computers the arrow keys alone already change a list's choice.
  const save = document.createElement('button');
  save.type = 'button';
  save.textContent = 'Save reason';
  save.addEventListener('click', () => {
    if (select.value) void change(card, photo.id, 'reason', { reason: select.value });
    else select.focus();
  });

  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'quiet';
  remove.textContent = 'Delete photo';
  remove.addEventListener('click', () => {
    if (remove.dataset.sure) void change(card, photo.id, 'delete', {});
    else {
      remove.dataset.sure = 'yes';
      remove.textContent = 'Delete for good?';
    }
  });
  remove.addEventListener('blur', () => {
    delete remove.dataset.sure;
    remove.textContent = 'Delete photo';
  });
  const actions = document.createElement('p');
  actions.className = 'team-actions';
  actions.append(save, remove);
  card.append(image, title, dates, label, actions);
  return card;
}

async function loadPicture(photo) {
  const image = document.querySelector(`#photos [data-photo="${CSS.escape(photo.id)}"] img`);
  if (!pictures.has(photo.id)) {
    const asked = { all: generation, list: views.photos };
    let blob;
    try {
      blob = await team(`/v1/team/photos/${encodeURIComponent(photo.id)}/image`, null, { read: 'blob' });
    } catch (error) {
      if (error.status !== 404) throw error;
      image.alt = 'This photo is already deleted.';
      return;
    }
    // Signed out, or a newer list: this photo must not stay in memory.
    if (asked.all !== generation || asked.list !== views.photos) throw new Stale();
    pictures.set(photo.id, URL.createObjectURL(blob));
  }
  image.src = pictures.get(photo.id);
}

/** Sort or delete one photo, then show the list as it is now. Never rejects: load() shows a failure. */
function change(card, id, action, fields) {
  for (const control of card.querySelectorAll('select, button')) control.disabled = true;
  return load(async () => {
    try {
      await team(`/v1/team/photos/${encodeURIComponent(id)}/${action}`, null, { form: fields });
    } catch (error) {
      if (error.status !== 404) {
        for (const control of card.querySelectorAll('select, button')) control.disabled = false;
        throw error;
      }
      // Already deleted, by its sender or after 90 days: the new list no longer has it.
    }
    await showPhotos();
    $('photo-count').focus();
  });
}
