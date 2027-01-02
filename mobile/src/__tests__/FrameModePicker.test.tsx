import { fireEvent, render, screen } from '@testing-library/react-native';
import { ScrollView } from 'react-native';

import { FrameModePicker } from '../screens/FrameModePicker';

describe('the mode picker on a narrow phone', () => {
  it('names only the chosen mode, while every mode keeps its spoken name', async () => {
    const onChange = jest.fn();
    await render(<FrameModePicker mode="portrait" onChange={onChange} />);
    expect(screen.getByText('Portrait')).toBeTruthy();
    expect(screen.queryByText('Landscape')).toBeNull();
    expect(screen.getByRole('radio', { name: 'Landscape' })).toBeTruthy();
    await fireEvent.press(screen.getByRole('radio', { name: 'Landscape' }));
    expect(onChange).toHaveBeenCalledWith('landscape');
  });
});

describe('a row of modes wider than the room for it', () => {
  const option = (name: string, x: number, width: number) =>
    fireEvent(screen.getByRole('radio', { name }), 'layout', { nativeEvent: { layout: { x, y: 3, width, height: 48 } } });

  async function measured(mode: 'portrait' | 'landscape' | 'hands-free', view: number) {
    const scrollTo = jest.spyOn(ScrollView.prototype as unknown as { scrollTo: (to: { x: number }) => void }, 'scrollTo').mockImplementation(() => undefined);
    scrollTo.mockClear();
    await render(<FrameModePicker mode={mode} onChange={jest.fn()} />);
    const row = screen.getByLabelText('Frame shape');
    await fireEvent(row, 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: view, height: 54 } } });
    await fireEvent(row, 'contentSizeChange', 320, 54);
    // Nothing to scroll to before the chosen shape is measured.
    expect(scrollTo).not.toHaveBeenCalled();
    await option('Portrait', 3, 48);
    await option('Landscape', 51, 170);
    await option('Hands-free', 147, 170);
    return scrollTo;
  }

  afterEach(() => jest.restoreAllMocks());

  it.each([
    ['portrait', 200, 0], // the first one: at the start
    ['landscape', 200, 36], // in the middle
    ['hands-free', 200, 120], // the last one: as far as the row goes
    ['hands-free', 400, 0], // everything fits
  ] as const)('shows %s in full in a row of %i', async (mode, view, x) => {
    const scrollTo = await measured(mode, view);
    expect(scrollTo).toHaveBeenLastCalledWith({ x });
  });

  it('has touch targets of 48', async () => {
    await render(<FrameModePicker mode="portrait" onChange={jest.fn()} />);
    expect(screen.getByRole('radio', { name: 'Auto' })).toHaveStyle({ minWidth: 48, minHeight: 48 });
  });
});
