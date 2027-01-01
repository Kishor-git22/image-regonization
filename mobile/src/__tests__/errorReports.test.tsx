// The error reports card in Settings (#405): says what is sent, and a switch that turns it off.
import { fireEvent, render, screen } from '@testing-library/react-native';

import { reportsAllowed } from '../errorReports';
import { errorReportsBuiltIn, errorReportsOn, setErrorReports } from '../errors';
import { SettingsScreen } from '../screens/SettingsScreen';

jest.mock('../errorReports', () => ({ reportsAllowed: jest.fn(() => true) }));
jest.mock('../errors', () => ({ DAILY_LIMIT: 3, errorReportsBuiltIn: jest.fn(() => true), errorReportsOn: jest.fn(() => true), setErrorReports: jest.fn() }));

const show = () => render(<SettingsScreen initial={null} onSave={jest.fn()} />);
const toggle = () => screen.getByLabelText('Send error reports');

/** The saved choice, and whether reports are being sent now. */
function choice(saved: boolean, sending = saved) {
  jest.mocked(reportsAllowed).mockReturnValue(saved);
  jest.mocked(errorReportsOn).mockReturnValue(sending);
}

beforeEach(() => {
  jest.mocked(setErrorReports).mockReset();
  choice(true);
  jest.mocked(errorReportsBuiltIn).mockReturnValue(true);
});

it('says what a report holds, who gets it and what is never added', async () => {
  await show();
  for (const text of [/the phone's model and system/, /through GlitchTip/, /sees the internet address/, /Never added: your photos, your key, your location or your name\./, /at most 3 a day/]) {
    expect(screen.getByText(text)).toBeTruthy();
  }
});

it('says what anyone can see on GitHub, and nothing more is public', async () => {
  await show();
  expect(screen.getByText(/^Anyone can see: on GitHub, what type of error it was, that it came from the phone app, how often it happened and when\. Nothing else/)).toBeTruthy();
});

it("says that the error's own text is cleaned automatically, and does not promise that nothing can slip through", async () => {
  await show();
  expect(screen.getByText(/own text is cleaned automatically: keys, email addresses and IP addresses that the app recognises are taken out/)).toBeTruthy();
  expect(screen.queryByText(/Never sent/)).toBeNull();
});

it('shows the saved choice and changes it at once, without Save', async () => {
  choice(false);
  await show();
  expect(toggle().props.value).toBe(false);
  await fireEvent(toggle(), 'valueChange', true);
  expect(setErrorReports).toHaveBeenLastCalledWith(true);
  expect(toggle().props.value).toBe(true);
  await fireEvent(toggle(), 'valueChange', false);
  expect(setErrorReports).toHaveBeenLastCalledWith(false);
  expect(toggle().props.value).toBe(false);
});

it.each([
  [true, false, /could not save it/],
  [false, true, /Could not turn error reports on/],
])('says so when the choice cannot be saved (%p to %p), and shows off, because nothing is sent', async (from, to, message) => {
  choice(from);
  jest.mocked(setErrorReports).mockImplementationOnce(() => {
    throw new Error('storage is full');
  });
  await show();
  await fireEvent(toggle(), 'valueChange', to);
  expect(screen.getByRole('alert')).toHaveTextContent(message);
  expect(toggle().props.value).toBe(false);
  await fireEvent(toggle(), 'valueChange', to);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('still says that turning it off was not saved when Settings is opened again', async () => {
  choice(true, false);
  await show();
  expect(toggle().props.value).toBe(false);
  expect(screen.getByRole('alert')).toHaveTextContent(/only until ArtLens is closed/);
});

it('is hidden in a build that cannot send reports', async () => {
  jest.mocked(errorReportsBuiltIn).mockReturnValue(false);
  await show();
  expect(screen.queryByText('Send error reports')).toBeNull();
});
