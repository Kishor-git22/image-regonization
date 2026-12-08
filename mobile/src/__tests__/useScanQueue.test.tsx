import { act, renderHook, waitFor } from '@testing-library/react-native';
import { AppState } from 'react-native';

import { scan } from '../api';
import { enqueue, flush, readQueue } from '../queue';
import { RETRY_EVERY_MS, useScanQueue } from '../useScanQueue';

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
jest.mock('../queue', () => ({ enqueue: jest.fn(async () => 2), flush: jest.fn(async () => []), readQueue: jest.fn(async () => []) }));
jest.mock('../api', () => ({ ...jest.requireActual('../api'), scan: jest.fn(async () => ({ status: 'no_match' })) }));
jest.mock('../device', () => ({ deviceHeaders: jest.fn(async () => ({ 'X-Install-Id': 'from-device' })) }));
const mockFeatures = { offlineQueue: true, smallImages: true };
jest.mock('../features', () => ({
  get features() {
    return mockFeatures;
  },
}));

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const finished = { id: 'q1', createdAt: 1, result: { status: 'no_match' as const } };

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
  jest.mocked(flush).mockResolvedValueOnce([]);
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
