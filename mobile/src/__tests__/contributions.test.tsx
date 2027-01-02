import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import { AccessibilityInfo, BackHandler } from 'react-native';

import app from '../../app.json';
import { REQUEST_TIMEOUT_MS } from '../config';
import { deletePhoto, formatDay, photosWanted, sendPhoto } from '../contributions';
import { DeleteSentPhoto } from '../screens/DeleteSentPhoto';
import { HelpImprove } from '../screens/HelpImprove';
import { ResultScreen } from '../screens/ResultScreen';

const mockFiles: string[] = [];
jest.mock('expo-file-system', () => ({
  File: class extends Blob {
    constructor(uri: string) {
      super(['jpeg-bytes'], { type: 'image/jpeg' });
      mockFiles.push(uri);
    }
  },
}));

const settings = { apiUrl: 'https://api.example', apiKey: 'k'.repeat(32) };
const photo = { uri: 'file:///small.jpg', width: 768, height: 576 };
const CODE = 'ABCD-EFGH-IJKL-MNOP-QRST-UVWX';
const SENT = { code: CODE, delete_on: '2027-03-31' };
const OPEN = { open: true, keep_days: 90 };

function reply(status: number, body: unknown) {
  return { ok: status < 400, status, json: async () => body } as Response;
}
const answering = (status: number, body: unknown) => jest.fn(async () => reply(status, body));
const callOf = (fetchImpl: jest.Mock, index = 0) => fetchImpl.mock.calls[index] as unknown as [string, RequestInit];

describe('asking whether photos are wanted', () => {
  it('says for how many days a photo is kept', async () => {
    const fetchImpl = answering(200, OPEN);
    await expect(photosWanted(settings, fetchImpl)).resolves.toBe(90);
    expect(callOf(fetchImpl)[0]).toBe('https://api.example/v1/contributions');
  });

  it.each([
    ['switched off', 200, { open: false, keep_days: 90 }],
    ['an older server', 404, { detail: 'Not Found' }],
    ['an odd answer', 200, { open: true }],
    ['days that make no sense', 200, { open: true, keep_days: -1 }],
    ['no object', 200, 'yes'],
  ])('says no: %s', async (_name, status, body) => {
    await expect(photosWanted(settings, answering(status, body))).resolves.toBeNull();
  });

  it('says no without a connection', async () => {
    await expect(photosWanted(settings, jest.fn().mockRejectedValue(new TypeError('offline')))).resolves.toBeNull();
  });
});

describe('sending a photo', () => {
  it('sends the photo, the yes and the name, with the key and nothing about the phone', async () => {
    const fetchImpl = answering(201, SENT);
    await expect(sendPhoto(photo, ' Sunflowers ', settings, fetchImpl)).resolves.toEqual({ code: CODE, deleteOn: '2027-03-31' });
    const [url, init] = callOf(fetchImpl);
    expect(url).toBe('https://api.example/v1/contributions');
    expect(init.headers).toEqual({ 'X-API-Key': settings.apiKey, Accept: 'application/json' });
    const form = init.body as FormData;
    expect([form.get('consent'), form.get('title'), form.getAll('image').length]).toEqual(['true', 'Sunflowers', 1]);
    expect(mockFiles.at(-1)).toBe(photo.uri);
  });

  it('leaves the name out when the visitor does not know it', async () => {
    const fetchImpl = answering(201, SENT);
    await sendPhoto(photo, null, settings, fetchImpl);
    expect((callOf(fetchImpl)[1].body as FormData).has('title')).toBe(false);
  });

  it.each([
    [429, /tomorrow/],
    [404, /not taking photos/],
    [503, /not taking photos/],
    [500, /had a problem/],
  ])('explains a %s', async (status, words) => {
    await expect(sendPhoto(photo, null, settings, answering(status, {}))).rejects.toThrow(words);
  });

  it.each([{ code: '<b>x</b>', delete_on: '2027-03-31' }, { code: CODE, delete_on: 'soon' }, {}])('refuses an odd answer', async (body) => {
    await expect(sendPhoto(photo, null, settings, answering(201, body))).rejects.toThrow('ArtLens sent an unexpected answer.');
  });

  it('says when there is no connection, and when it is too slow', async () => {
    await expect(sendPhoto(photo, null, settings, jest.fn().mockRejectedValue(new TypeError('x')))).rejects.toThrow(/No connection/);
    jest.useFakeTimers();
    try {
      const slow = jest.fn((_url: unknown, init?: RequestInit) => new Promise<Response>((_, reject) => init?.signal?.addEventListener('abort', () => reject(new Error('aborted')))));
      const sending = expect(sendPhoto(photo, null, settings, slow as unknown as typeof fetch)).rejects.toThrow(/too slow/);
      jest.advanceTimersByTime(REQUEST_TIMEOUT_MS);
      await sending;
    } finally {
      jest.useRealTimers();
    }
  });
});

it('deletes with the code in the body, never in the address', async () => {
  const fetchImpl = answering(200, { deleted: true });
  await deletePhoto(` ${CODE} `, settings, fetchImpl);
  const [url, init] = callOf(fetchImpl);
  expect(url).toBe('https://api.example/v1/contributions/delete');
  expect((init.body as FormData).get('code')).toBe(CODE);
  await expect(deletePhoto('x', settings, answering(404, {}))).rejects.toThrow(/No photo has this code/);
});

it('writes a day in words', () => expect(formatDay('2027-03-31')).toBe('31 Mar 2027'));

it('says in both camera permission texts that a photo is stored only by choice', () => {
  const picker = app.expo.plugins.find((plugin) => Array.isArray(plugin) && plugin[0] === 'expo-image-picker') as [string, { cameraPermission: string }];
  for (const text of [app.expo.ios.infoPlist.NSCameraUsageDescription, picker[1].cameraPermission]) {
    expect(text).toMatch(/not stored unless you choose to send one\.$/);
  }
});

describe('the screens', () => {
  const realFetch = globalThis.fetch;
  const server = jest.fn();
  beforeEach(() => {
    server.mockReset();
    globalThis.fetch = server as unknown as typeof fetch;
  });
  afterEach(() => {
    globalThis.fetch = realFetch;
  });

  async function openQuestion() {
    server.mockResolvedValueOnce(reply(200, OPEN));
    await render(<HelpImprove photo={photo} settings={settings} onSending={jest.fn()} />);
    await fireEvent.press(await screen.findByText('Help improve ArtLens'));
  }
  const send = () => screen.getByLabelText('I agree, send this photo');

  it('shows nothing while the server takes no photos', async () => {
    server.mockResolvedValueOnce(reply(200, { open: false, keep_days: 90 }));
    await render(<HelpImprove photo={photo} settings={settings} onSending={jest.fn()} />);
    await waitFor(() => expect(server).toHaveBeenCalled());
    await act(async () => undefined);
    expect(screen.toJSON()).toBeNull();
  });

  it('ignores an answer that comes after the visitor left', async () => {
    let answer: (response: Response) => void = () => undefined;
    server.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const { unmount } = await render(<HelpImprove photo={photo} settings={settings} onSending={jest.fn()} />);
    await unmount();
    await act(async () => answer(reply(200, OPEN)));
    expect(server).toHaveBeenCalledTimes(1);
  });

  it('explains everything and sends nothing until the visitor names the artwork and agrees', async () => {
    await openQuestion();
    for (const words of [/this one photo, the day/, /location and other hidden details are removed/, /test and train ArtLens/, /90 days/, /a code that deletes it/, /photos that show people/]) {
      expect(screen.getByText(words)).toBeTruthy();
    }
    expect(send().props.accessibilityState.disabled).toBe(true);
    await fireEvent.press(send());
    expect(server).toHaveBeenCalledTimes(1); // only the first question, whether photos are wanted
    await fireEvent.changeText(screen.getByLabelText('What is the artwork called?'), 'Sunflowers');
    server.mockResolvedValueOnce(reply(201, SENT));
    await fireEvent.press(send());
    expect(await screen.findByText(CODE)).toBeTruthy();
    expect(screen.getByText(/deleted on 31 Mar 2027/)).toBeTruthy();
    expect(server).toHaveBeenCalledTimes(2);
  });

  it('takes "I don\'t know" instead of a name, and then sends none', async () => {
    await openQuestion();
    await fireEvent.changeText(screen.getByLabelText('What is the artwork called?'), 'typed first');
    await fireEvent.press(screen.getByRole('checkbox', { name: "I don't know" }));
    server.mockResolvedValueOnce(reply(201, SENT));
    await fireEvent.press(send());
    await screen.findByText(CODE);
    expect((callOf(server, 1)[1].body as FormData).has('title')).toBe(false);
  });

  it("sends nothing after Don't send", async () => {
    await openQuestion();
    await fireEvent.press(screen.getByText("Don't send"));
    expect(screen.getByText('Help improve ArtLens')).toBeTruthy();
    expect(server).toHaveBeenCalledTimes(1);
  });

  it('says why a photo was not sent, and can send it again', async () => {
    await openQuestion();
    await fireEvent.press(screen.getByRole('checkbox', { name: "I don't know" }));
    server.mockResolvedValueOnce(reply(429, {}));
    await fireEvent.press(send());
    expect(await screen.findByRole('alert')).toHaveTextContent(/tomorrow/);
    server.mockResolvedValueOnce(reply(201, SENT));
    await fireEvent.press(send());
    expect(await screen.findByText(CODE)).toBeTruthy();
  });

  it('can delete the photo at once, and keeps the code when that fails', async () => {
    await openQuestion();
    await fireEvent.press(screen.getByRole('checkbox', { name: "I don't know" }));
    server.mockResolvedValueOnce(reply(201, SENT));
    await fireEvent.press(send());
    await screen.findByText(CODE);
    server.mockRejectedValueOnce(new TypeError('offline'));
    await fireEvent.press(screen.getByText('Delete my photo now'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/No connection/);
    expect(screen.getByText(CODE)).toBeTruthy();
    server.mockResolvedValueOnce(reply(200, { deleted: true }));
    await fireEvent.press(screen.getByText('Delete my photo now'));
    expect(await screen.findByText('Your photo is deleted.')).toBeTruthy();
    expect(screen.queryByText(CODE)).toBeNull();
  });

  it('keeps the visitor on the page until the code has arrived', async () => {
    const backs: (() => boolean | null | undefined)[] = [];
    const listening = jest.spyOn(BackHandler, 'addEventListener').mockImplementation((_event, handler) => {
      backs.push(handler as () => boolean | null | undefined);
      return { remove: () => undefined };
    });
    const onDone = jest.fn();
    server.mockResolvedValueOnce(reply(200, OPEN));
    await render(<ResultScreen result={{ status: 'no_match' }} photo={photo} settings={settings} onDone={onDone} />);
    await fireEvent.press(await screen.findByText('Help improve ArtLens'));
    await fireEvent.press(screen.getByRole('checkbox', { name: "I don't know" }));
    let answer: (response: Response) => void = () => undefined;
    server.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    await fireEvent.press(send());
    await fireEvent.press(screen.getByText('Scan another'));
    expect(onDone).not.toHaveBeenCalled();
    expect(backs.at(-1)?.()).toBe(true); // Android's Back stays too
    await act(async () => answer(reply(201, SENT)));
    expect(await screen.findByText(CODE)).toBeTruthy();
    await fireEvent.press(screen.getByText('Scan another'));
    expect(onDone).toHaveBeenCalledTimes(1);
    listening.mockRestore();
  });

  it('deletes a photo sent earlier from Settings, with its code', async () => {
    const announce = jest.spyOn(AccessibilityInfo, 'announceForAccessibility');
    announce.mockClear();
    await render(<DeleteSentPhoto settings={settings} />);
    const field = screen.getByLabelText('Code of the photo');
    await fireEvent.changeText(field, CODE);
    server.mockResolvedValueOnce(reply(404, {}));
    await fireEvent.press(screen.getByText('Delete photo'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/No photo has this code/);
    server.mockResolvedValueOnce(reply(200, { deleted: true }));
    await fireEvent.press(screen.getByText('Delete photo'));
    expect(await screen.findByText('Your photo is deleted.')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(field.props.value).toBe('');
    expect(announce.mock.calls.flat()).toEqual(['No photo has this code. It may already be deleted.', 'Your photo is deleted.']);
  });
});
