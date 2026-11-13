import * as SecureStore from 'expo-secure-store';

import { deviceHeaders, resetDeviceHeaders } from '../device';

jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    WHEN_UNLOCKED_THIS_DEVICE_ONLY: 'device-only',
    getItemAsync: jest.fn(async (key: string) => store.get(key) ?? null),
    setItemAsync: jest.fn(async (key: string, value: string) => void store.set(key, value)),
    __store: store,
  };
});
jest.mock('expo-crypto', () => ({ randomUUID: jest.fn(() => 'uuid-1') }));
jest.mock('expo-device', () => ({ modelName: 'iPhone 13' }));
jest.mock('expo-constants', () => ({ __esModule: true, default: { expoConfig: { version: '1.0.0' } } }));

const store = (SecureStore as unknown as { __store: Map<string, string> }).__store;

beforeEach(() => {
  store.clear();
  resetDeviceHeaders();
  jest.clearAllMocks();
});

it('labels requests with the model, app version and a new install id', async () => {
  await expect(deviceHeaders()).resolves.toEqual({
    'X-Install-Id': 'uuid-1',
    'X-Device-Model': 'iPhone 13',
    'X-App-Version': '1.0.0',
  });
  expect(SecureStore.setItemAsync).toHaveBeenCalledWith('artlens.installId', 'uuid-1', { keychainAccessible: 'device-only' });
});

it('keeps the same install id across launches', async () => {
  store.set('artlens.installId', 'saved-id');
  await expect(deviceHeaders()).resolves.toMatchObject({ 'X-Install-Id': 'saved-id' });
  expect(SecureStore.setItemAsync).not.toHaveBeenCalled();
});

it('reads the store only once per launch', async () => {
  await deviceHeaders();
  await deviceHeaders();
  expect(SecureStore.getItemAsync).toHaveBeenCalledTimes(1);
});
