import { fireEvent, render, screen } from '@testing-library/react-native';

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
