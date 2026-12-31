// "Help improve ArtLens" on the web scanner (#494): send one photo that found no match, only after the
// visitor reads what happens to it and agrees. Loaded before scan.js and uses its helpers.
// The photo and its code stay in this page's memory: they are never stored, and gone after a refresh.
'use strict';

const SEND_MS = 45_000; // as long as the phone app waits
const help = { photo: null, code: null, picture: null, busy: false };

/** Send a request with this browser's key, renewing a refused key once, as a scan does. */
async function helpCall(path, form) {
  const send = async (apiKey) => (await call(path, { method: form ? 'POST' : 'GET', headers: { 'X-API-Key': apiKey }, body: form, signal: AbortSignal.timeout(SEND_MS) })).json();
  return withKey(send);
}

function resetHelp() {
  if (help.picture) URL.revokeObjectURL(help.picture);
  Object.assign(help, { photo: null, code: null, picture: null });
  $('help-picture').removeAttribute('src');
  $('help-form').reset();
  $('help-code').textContent = '';
  helpStep(null);
}

/** One part of the section at a time: the button, the question, or the code. Null hides them all. */
function helpStep(step) {
  $('help').hidden = step === null;
  for (const name of ['offer', 'form', 'done']) $(`help-${name}`).hidden = name !== step;
  $('help-state').textContent = '';
}

/** Show the button for this photo, but only while the server takes photos. */
async function offerHelp(photo) {
  const screen = shown;
  let answer;
  try {
    answer = await helpCall('/v1/contributions');
  } catch {
    return; // no connection, or an older server: the button just isn't offered
  }
  if (screen !== shown || !isRecord(answer) || answer.open !== true || !Number.isSafeInteger(answer.keep_days)) return;
  help.photo = photo;
  $('help-days').textContent = String(answer.keep_days);
  helpStep('offer');
}

function askHelp() {
  say(''); // the "No match." pill would cover the buttons
  if (!help.picture) help.picture = URL.createObjectURL(help.photo);
  $('help-picture').src = help.picture;
  helpStep('form');
  onHelpName();
  $('help-title').focus();
}

/** The name or "I don't know" is needed before sending, so a missing name is always meant. */
function onHelpName() {
  const unknown = $('help-unknown').checked;
  $('help-name').disabled = unknown;
  $('help-send').disabled = help.busy || (!unknown && !$('help-name').value.trim());
}

/** While a photo is being sent, stay here: its answer brings the only copy of its code. */
function helpBusy(busy) {
  help.busy = busy;
  $('help-name').readOnly = busy;
  $('help-unknown').disabled = busy;
  for (const id of ['help-cancel', 'again']) $(id).disabled = busy;
  document.querySelector('#result [data-back]').disabled = busy;
  onHelpName();
}

function helpDay(day) {
  const { date, month, year } = dayParts(day);
  return `${date} ${month} ${year}`;
}

async function sendHelp() {
  if (help.busy || !help.photo) return;
  const screen = shown;
  const form = new FormData();
  form.append('image', help.photo, 'photo.jpg');
  form.append('consent', 'true');
  if (!$('help-unknown').checked) form.append('title', $('help-name').value.trim());
  helpBusy(true);
  $('help-state').textContent = 'Sending…';
  try {
    const answer = await helpCall('/v1/contributions', form);
    if (screen !== shown || current !== 'result') {
      // Left with the browser's own Back: the code could be missed for good, so the photo goes.
      if (isRecord(answer) && shortText(answer.code, 64)) await deleteSent(answer.code);
      if (screen === shown) $('help-state').textContent = 'You left before the code arrived, so the photo was not kept.';
      return;
    }
    if (!isRecord(answer) || !shortText(answer.code, 64) || !DATE.test(answer.delete_on || '')) throw new ApiError(0, 'The server sent an unexpected answer.');
    help.code = answer.code;
    helpStep('done');
    $('help-code').textContent = answer.code;
    $('help-until').textContent = helpDay(answer.delete_on);
    $('help-thanks').focus();
  } catch (error) {
    if (screen === shown) $('help-state').textContent = error instanceof ApiError ? error.message : 'The photo could not be sent. Try again.';
  } finally {
    helpBusy(false);
  }
}

/** Delete a sent photo with its code. Resolves to what to tell the visitor. */
async function deleteSent(code) {
  const form = new FormData();
  form.append('code', code);
  try {
    await helpCall('/v1/contributions/delete', form);
    return { deleted: true, message: 'Your photo is deleted.' };
  } catch (error) {
    return { deleted: false, message: error instanceof ApiError ? error.message : 'The photo could not be deleted. Try again.' };
  }
}

async function deleteJustSent() {
  const screen = shown;
  $('help-delete').disabled = true;
  const { deleted, message } = await deleteSent(help.code);
  $('help-delete').disabled = false;
  if (screen !== shown) return;
  if (deleted) {
    helpStep(null);
    $('help').hidden = false; // only the message is left
  }
  $('help-state').textContent = message;
}

async function deleteByCode(event) {
  event.preventDefault();
  $('sent-delete').disabled = true;
  $('sent-state').textContent = 'Deleting…';
  const { deleted, message } = await deleteSent($('sent-code').value.trim());
  $('sent-delete').disabled = false;
  $('sent-state').textContent = message;
  if (deleted) $('sent-form').reset();
}

document.addEventListener('DOMContentLoaded', () => {
  $('help-open').addEventListener('click', askHelp);
  $('help-send').addEventListener('click', sendHelp);
  // Return on the keyboard only closes it: a photo is sent by pressing "I agree", never by typing.
  $('help-form').addEventListener('submit', (event) => {
    event.preventDefault();
    $('help-name').blur();
  });
  $('help-form').addEventListener('input', onHelpName);
  $('help-cancel').addEventListener('click', () => helpStep('offer'));
  $('help-delete').addEventListener('click', deleteJustSent);
  $('sent-form').addEventListener('submit', deleteByCode);
});
