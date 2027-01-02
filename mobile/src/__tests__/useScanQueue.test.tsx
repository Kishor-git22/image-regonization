import { act, renderHook, waitFor } from '@testing-library/react-native';
import { AppState } from 'react-native';

import { scan } from '../api';
import { RETRY_EVERY_MS } from '../backOnline';
import { ANSWER_MAX_AGE_MS, clearLost, enqueue, flush, forgetAnswer, readAnswers, readLost, readQueue } from '../queue';
import { builtInApiUrl } from '../register';
import { FORMER_SERVERS } from '../settings';
import { useScanQueue } from '../useScanQueue';

const mockNetwork: { listener: ((event: { isConnected?: boolean; isInternetReachable?: boolean }) => void) | null } = {
  listener: null,
};
const mockRemove = jest.fn();
jest.mock('expo-network', () => ({
  addNetworkStateListener: (listener: (event: object) => void) => {
    mockNetwork.listener = listener;
    return { remove: mockRemove };
  },
}));
jest.mock('../queue', () => ({
  enqueue: jest.fn(async () => 2),
  ANSWER_MAX_AGE_MS: 7 * 24 * 60 * 60 * 1000,
  clearLost: jest.fn(async () => undefined),
  flush: jest.fn(async () => []),
  forgetAnswer: jest.fn(),
  readAnswers: jest.fn(async () => []),
  readLost: jest.fn(async () => 0),
  readQueue: jest.fn(async () => []),
}));
jest.mock('../register', () => ({ builtInApiUrl: jest.fn(() => null) }));
jest.mock('../api', () => ({ ...jest.requireActual('../api'), scan: jest.fn(async () => ({ status: 'no_match' })) }));
jest.mock('../device', () => ({ deviceHeaders: jest.fn(async () => ({ 'X-Install-Id': 'from-device' })) }));
const mockFeatures = { offlineQueue: true, smallImages: true };
jest.mock('../features', () => ({
  get features() {
    return mockFeatures;
  },
}));

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const finished = { id: 'q1', server: settings.apiUrl, createdAt: Date.now(), result: { status: 'no_match' as const } };

beforeEach(() => {
  jest.clearAllMocks();
  mockFeatures.offlineQueue = true;
  mockNetwork.listener = null;
});

it('sends waiting scans on start, and lists the ones that finished', async () => {
  jest.mocked(flush).mockResolvedValueOnce([finished]);
  const { result } = await renderHook(() => useScanQueue(settings, { 'X-Install-Id': 'id-1' }));
  await act(async () => undefined);
  expect(result.current.ready).toEqual([finished]);
  expect(flush).toHaveBeenCalled();
  // The send function scans with the current settings and phone labels.
  const send = jest.mocked(flush).mock.calls[0][0];
  await send({ uri: 'file:///q.jpg', width: 1, height: 1 });
  expect(scan).toHaveBeenCalledWith({ uri: 'file:///q.jpg', width: 1, height: 1 }, settings, { device: { 'X-Install-Id': 'id-1' } });
});

it('sends waiting scans through the sender it is given (the app renews a refused key with it)', async () => {
  const sendScan = jest.fn(async () => ({ status: 'no_match' as const }));
  await renderHook(() => useScanQueue(settings, { 'X-Install-Id': 'id-1' }, sendScan));
  await waitFor(() => expect(flush).toHaveBeenCalled());
  const send = jest.mocked(flush).mock.calls[0][0];
  await expect(send({ uri: 'file:///q.jpg', width: 1, height: 1 })).resolves.toEqual({ status: 'no_match' });
  expect(sendScan).toHaveBeenCalledWith({ uri: 'file:///q.jpg', width: 1, height: 1 }, settings, { 'X-Install-Id': 'id-1' });
  expect(scan).not.toHaveBeenCalled();
});

it('sends again when the phone is back online, but not while still offline', async () => {
  await renderHook(() => useScanQueue(settings, {}));
  await waitFor(() => expect(flush).toHaveBeenCalled()); // the send on start has run
  await act(async () => undefined);
  jest.mocked(flush).mockClear();
  await act(async () => mockNetwork.listener?.({ isConnected: false }));
  expect(flush).not.toHaveBeenCalled();
  await act(async () => mockNetwork.listener?.({ isConnected: true, isInternetReachable: false }));
  expect(flush).not.toHaveBeenCalled();
  await act(async () => mockNetwork.listener?.({ isConnected: true, isInternetReachable: true }));
  expect(flush).toHaveBeenCalledTimes(1);
});

it('sends again when the app comes back to the front', async () => {
  const listeners: ((state: string) => void)[] = [];
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_type, handler) => {
    listeners.push(handler as (state: string) => void);
    return { remove: jest.fn() } as unknown as ReturnType<typeof AppState.addEventListener>;
  });
  await renderHook(() => useScanQueue(settings, {}));
  await waitFor(() => expect(flush).toHaveBeenCalled()); // the send on start has run
  await act(async () => undefined);
  jest.mocked(flush).mockClear();
  await act(async () => listeners.forEach((listener) => listener('background')));
  expect(flush).not.toHaveBeenCalled();
  await act(async () => listeners.forEach((listener) => listener('active')));
  expect(flush).toHaveBeenCalledTimes(1);
});

it('keeps a photo and reports how many are waiting; a finished scan can be dismissed', async () => {
  jest.mocked(flush).mockResolvedValueOnce([finished]);
  jest.mocked(readQueue).mockResolvedValue([]);
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  await act(async () => result.current.keep({ uri: 'file:///s.jpg', width: 1, height: 1 }));
  expect(enqueue).toHaveBeenCalledWith({ uri: 'file:///s.jpg', width: 1, height: 1 });
  expect(result.current.waiting).toBe(2);
  await act(async () => result.current.dismiss('q1'));
  expect(result.current.ready).toEqual([]);
  expect(forgetAnswer).toHaveBeenCalledWith('q1'); // gone after a restart too
});

it('does nothing without settings, and stops listening when closed', async () => {
  const { unmount } = await renderHook(() => useScanQueue(null, {}));
  await act(async () => undefined);
  expect(flush).not.toHaveBeenCalled();
  await unmount();
  expect(mockRemove).toHaveBeenCalled();
});

it('switched off, never sends or listens', async () => {
  mockFeatures.offlineQueue = false;
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  expect(result.current.enabled).toBe(false);
  expect(flush).not.toHaveBeenCalled();
  expect(mockNetwork.listener).toBeNull();
});

it('labels saved scans with the phone even before any normal scan this session', async () => {
  await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  const send = jest.mocked(flush).mock.calls[0][0];
  await send({ uri: 'file:///q.jpg', width: 1, height: 1 });
  expect(scan).toHaveBeenCalledWith({ uri: 'file:///q.jpg', width: 1, height: 1 }, settings, { device: { 'X-Install-Id': 'from-device' } });
});

it('tries waiting scans again every so often, even when the network never changes (a hotspot)', async () => {
  jest.useFakeTimers();
  try {
    jest.mocked(readQueue).mockResolvedValue([{ id: 'q1', file: 'q1.jpg', width: 1, height: 1, createdAt: 1 }]);
    await renderHook(() => useScanQueue(settings, {}));
    await act(async () => undefined);
    jest.mocked(flush).mockClear();
    await act(async () => jest.advanceTimersByTime(RETRY_EVERY_MS));
    expect(flush).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
    jest.mocked(readQueue).mockResolvedValue([]);
  }
});

it('does not keep trying when nothing is waiting', async () => {
  jest.useFakeTimers();
  try {
    await renderHook(() => useScanQueue(settings, {}));
    await act(async () => undefined);
    jest.mocked(flush).mockClear();
    await act(async () => jest.advanceTimersByTime(RETRY_EVERY_MS * 3));
    expect(flush).not.toHaveBeenCalled();
  } finally {
    jest.useRealTimers();
  }
});

it('shows answers from before the app was closed first, and each once', async () => {
  const older = { ...finished, id: 'q0' };
  jest.mocked(readAnswers).mockResolvedValueOnce([older, finished]).mockResolvedValueOnce([older, finished]);
  jest.mocked(flush).mockResolvedValueOnce([finished]);
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  expect(result.current.ready).toEqual([older, finished]);
  await act(async () => mockNetwork.listener?.({ isConnected: true }));
  expect(result.current.ready).toEqual([older, finished]);
});

it('does not bring back an answer dismissed while the files were being read', async () => {
  let loaded: (answers: (typeof finished)[]) => void = () => undefined;
  jest.mocked(readAnswers).mockReturnValueOnce(new Promise((resolve) => (loaded = resolve)));
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => result.current.dismiss('q1'));
  await act(async () => loaded([finished]));
  expect(result.current.ready).toEqual([]);
});

it('does not bring back an answer dismissed while later scans were still being sent', async () => {
  let sent: (answers: (typeof finished)[]) => void = () => undefined;
  jest.mocked(flush).mockReturnValueOnce(new Promise((resolve) => (sent = resolve)));
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => result.current.dismiss('q1'));
  await act(async () => sent([finished]));
  expect(result.current.ready).toEqual([]);
});

it('still sends when the saved answers cannot be read', async () => {
  jest.mocked(readAnswers).mockRejectedValueOnce(new Error('x'));
  await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  expect(flush).toHaveBeenCalledWith(expect.anything(), settings.apiUrl);
});

it('lets an answer go a week after the scan, also while the app stays open', async () => {
  jest.mocked(flush).mockResolvedValueOnce([finished]);
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  expect(result.current.ready).toEqual([finished]);
  const later = jest.spyOn(Date, 'now').mockReturnValue(finished.createdAt + ANSWER_MAX_AGE_MS + 1);
  await act(async () => mockNetwork.listener?.({ isConnected: true }));
  later.mockRestore();
  expect(result.current.ready).toEqual([]);
});

it('shows only answers of the server in use, and follows a move of ArtLens', async () => {
  const elsewhere = { ...finished, id: 'q2', server: 'https://other.test' };
  const moved = { ...finished, id: 'q3', server: FORMER_SERVERS[0] };
  jest.mocked(readAnswers).mockResolvedValue([elsewhere, moved]);
  try {
    const { result, rerender } = await renderHook((current: typeof settings) => useScanQueue(current, {}), { initialProps: { ...settings, apiUrl: 'https://other.test' } });
    await act(async () => undefined);
    expect(result.current.ready).toEqual([elsewhere]);
    jest.mocked(builtInApiUrl).mockReturnValue('https://new.test');
    await rerender({ ...settings, apiUrl: 'https://new.test' });
    await act(async () => undefined);
    expect(result.current.ready).toEqual([moved]);
  } finally {
    jest.mocked(readAnswers).mockResolvedValue([]);
    jest.mocked(builtInApiUrl).mockReturnValue(null);
  }
});

it('says how many scans were given up, also after a sixth one, until the message is closed', async () => {
  jest.mocked(readLost).mockResolvedValueOnce(2).mockResolvedValueOnce(3);
  const { result } = await renderHook(() => useScanQueue(settings, {}));
  await act(async () => undefined);
  expect(result.current.lost).toBe(2);
  await act(async () => result.current.keep({ uri: 'file:///s.jpg', width: 1, height: 1 }));
  expect(result.current.lost).toBe(3);
  await act(async () => result.current.clearLost());
  expect(result.current.lost).toBe(0);
  expect(clearLost).toHaveBeenCalled();
});
