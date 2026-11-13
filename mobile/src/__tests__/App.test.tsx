import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import App from '../../App';
import { ScanError, scan } from '../api';
import { prepareForUpload } from '../photo';
import { loadSettings, saveSettings } from '../settings';

jest.mock('../settings', () => ({
  ...jest.requireActual('../settings'),
  loadSettings: jest.fn(),
  saveSettings: jest.fn(async () => undefined),
}));
jest.mock('../photo', () => ({ prepareForUpload: jest.fn(async () => ({ uri: 'file:///small.jpg', width: 1024, height: 768 })) }));
jest.mock('../api', () => ({ ...jest.requireActual('../api'), scan: jest.fn() }));
jest.mock('../device', () => ({ deviceHeaders: jest.fn(async () => ({ 'X-Install-Id': 'id-1' })) }));

const mockTakePicture = jest.fn(async () => ({ uri: 'file:///p.jpg', width: 4032, height: 3024 }));
jest.mock('expo-camera', () => {
  const { forwardRef, useImperativeHandle } = jest.requireActual('react');
  const { View } = jest.requireActual('react-native');
  return {
    useCameraPermissions: () => [{ granted: true }, jest.fn()],
    CameraView: forwardRef((_props: object, ref: unknown) => {
      useImperativeHandle(ref, () => ({ takePictureAsync: mockTakePicture }));
      return <View />;
    }),
  };
});

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };

beforeEach(() => jest.clearAllMocks());

it('asks for settings on first use, then opens the camera', async () => {
  jest.mocked(loadSettings).mockResolvedValue(null);
  await render(<App />);
  await fireEvent.changeText(await screen.findByLabelText('API address'), settings.apiUrl);
  await fireEvent.changeText(screen.getByLabelText('API key'), settings.apiKey);
  await fireEvent.press(screen.getByText('Save'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
  expect(saveSettings).toHaveBeenCalledWith(settings);
});

it('falls back to settings when they cannot be read', async () => {
  jest.mocked(loadSettings).mockRejectedValue(new Error('keychain locked'));
  await render(<App />);
  expect(await screen.findByText('Connect to ArtLens')).toBeTruthy();
});

it('scans a shrunken photo and shows the result, then scans again', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByText('No match')).toBeTruthy();
  expect(prepareForUpload).toHaveBeenCalledWith({ uri: 'file:///p.jpg', width: 4032, height: 3024 }, null);
  expect(scan).toHaveBeenCalledWith({ uri: 'file:///small.jpg', width: 1024, height: 768 }, settings, {
    device: { 'X-Install-Id': 'id-1' },
  });
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
});

it('keeps the camera open and explains a failed scan', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens. Check your signal or Wi-Fi.', true));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No connection/);
});

it('gives a general message for an unexpected failure', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(prepareForUpload).mockRejectedValueOnce(new Error('disk full'));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/Something went wrong/));
});

it('opens settings from the camera', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  await render(<App />);
  await fireEvent.press(await screen.findByText('Settings'));
  expect(await screen.findByText('Connect to ArtLens')).toBeTruthy();
});
