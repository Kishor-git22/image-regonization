import { render, screen } from '@testing-library/react-native';

import { frameFor } from '../frameModes';

describe('frame shapes', () => {
  it('fits a tall frame to a phone held upright', () => {
    expect(frameFor({ width: 400, height: 800 }, 'portrait')).toEqual({ x: 20, y: 160, width: 360, height: 480 });
  });

  it('fits a wide frame to a phone held upright', () => {
    expect(frameFor({ width: 400, height: 800 }, 'landscape')).toEqual({ x: 20, y: 265, width: 360, height: 270 });
  });

  it('shrinks a tall frame to the height when the preview is short', () => {
    const frame = frameFor({ width: 800, height: 400 }, 'portrait');
    expect(frame.height).toBe(288);
    expect(frame.width).toBe(216);
    expect(frame.x).toBe(292);
  });

  it('keeps every frame inside the preview with the right proportions', () => {
    for (const view of [
      { width: 320, height: 568 },
      { width: 430, height: 932 },
      { width: 1024, height: 768 },
    ]) {
      for (const mode of ['portrait', 'landscape'] as const) {
        const frame = frameFor(view, mode);
        expect(frame.x).toBeGreaterThanOrEqual(0);
        expect(frame.y).toBeGreaterThanOrEqual(0);
        expect(frame.x + frame.width).toBeLessThanOrEqual(view.width);
        expect(frame.y + frame.height).toBeLessThanOrEqual(view.height);
        expect(frame.width / frame.height).toBeCloseTo(mode === 'portrait' ? 0.75 : 4 / 3, 1);
      }
    }
  });
});

describe('switched off', () => {
  beforeEach(() => jest.resetModules());
  afterEach(() => jest.resetModules());

  it('uses the single default frame and shows no buttons', async () => {
    jest.doMock('../features', () => ({ features: { offlineQueue: true, smallImages: true, frameModes: false } }));
    const modes = jest.requireActual<typeof import('../frameModes')>('../frameModes');
    const photo = jest.requireActual<typeof import('../photo')>('../photo');
    const view = { width: 400, height: 800 };
    expect(modes.currentFrame(view, 'landscape')).toEqual(photo.frameIn(view));
    expect(modes.hintFor('landscape')).toBe('Fit the artwork inside the frame');
    const { FrameModePicker } = jest.requireActual<typeof import('../screens/FrameModePicker')>('../screens/FrameModePicker');
    await render(<FrameModePicker mode="portrait" onChange={jest.fn()} />);
    expect(screen.queryByRole('radio')).toBeNull();
  });
});
