import { act, render, screen } from '@testing-library/react-native';
import { Dimensions, StyleSheet } from 'react-native';

import { ConnectScreen } from '../screens/ConnectScreen';
import { QueueBanner } from '../screens/QueueBanner';
import { ResultScreen } from '../screens/ResultScreen';
import { SettingsScreen } from '../screens/SettingsScreen';
import { CONTENT_MAX, styles } from '../theme';

jest.mock('expo-secure-store', () => ({ WHEN_UNLOCKED_THIS_DEVICE_ONLY: 1 }));

/** Full width up to CONTENT_MAX, then centred. */
const COLUMN = { width: '100%', maxWidth: CONTENT_MAX, alignSelf: 'center' } as const;
const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };

beforeEach(() => {
  jest.spyOn(Dimensions, 'get').mockReturnValue({ width: 1280, height: 800, scale: 2, fontScale: 1 });
  globalThis.fetch = jest.fn(() => new Promise(() => undefined)) as unknown as typeof fetch;
});
afterEach(() => jest.restoreAllMocks());

it('is wider than a phone held upright, so phones keep the full width', () => {
  expect(CONTENT_MAX).toBeGreaterThanOrEqual(600);
  expect(StyleSheet.flatten(styles.content)).toMatchObject(COLUMN);
});

it('keeps the button under a result as wide as the result, while its bar runs the whole width', async () => {
  await render(<ResultScreen result={{ status: 'no_match' }} settings={settings} onDone={jest.fn()} />);
  const column = screen.getByTestId('footer-column');
  // The same side padding as the page, so the button lines up with the cards.
  expect(column).toHaveStyle({ ...COLUMN, paddingHorizontal: styles.content.padding });
  expect(column).toContainElement(screen.getByRole('button', { name: 'Scan another' }));
  expect(StyleSheet.flatten(column.parent?.props.style)).not.toHaveProperty('maxWidth');
});

it('keeps the card of waiting scans in the column', async () => {
  await render(<QueueBanner waiting={1} ready={[]} onOpen={jest.fn()} />);
  expect(screen.getByTestId('queue-banner')).toHaveStyle(COLUMN);
});

it('lines up the name above Settings before the app is set up', async () => {
  await render(<SettingsScreen initial={null} onSave={jest.fn()} />);
  await act(async () => undefined);
  expect(screen.getByText('ArtLens').parent).toHaveStyle(COLUMN);
});

it('keeps the buttons of the first connection in the column', async () => {
  await render(<ConnectScreen error="No connection to ArtLens." onRetry={jest.fn()} onManual={jest.fn()} />);
  expect(screen.getByText('Could not connect').parent).toHaveStyle(COLUMN);
});
