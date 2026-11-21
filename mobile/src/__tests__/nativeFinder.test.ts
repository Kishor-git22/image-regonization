import { NitroModules } from 'react-native-nitro-modules';

import { createNativeFinder, fromTopLeft, fromVision } from '../autoFrame/nativeFinder';

describe("the phone's own finder", () => {
  it('is missing (null) on an app build without it, so the app uses its own finder', () => {
    expect(createNativeFinder()).toBeNull();
  });

  it('is made from the native module when the build has it', () => {
    const finder = { findRectangles: jest.fn() };
    const spy = jest.spyOn(NitroModules, 'createHybridObject').mockReturnValue(finder as never);
    expect(createNativeFinder()).toBe(finder);
    expect(spy).toHaveBeenCalledWith('FrameFinder');
    spy.mockRestore();
  });
});

describe("Apple Vision's boxes", () => {
  it('are flipped from origin bottom-left to origin top-left', () => {
    // A box in the top-left quarter: in Vision it starts 0.6 up from the bottom.
    expect(fromVision({ x: 0.1, y: 0.6, width: 0.3, height: 0.3, confidence: 0.8 })).toEqual({
      x: 0.1,
      y: expect.closeTo(0.1),
      width: expect.closeTo(0.3),
      height: expect.closeTo(0.3),
      score: 0.8,
    });
  });

  it('are kept inside the frame', () => {
    const d = fromVision({ x: -0.1, y: -0.1, width: 1.3, height: 1.3, confidence: 1 });
    expect(d).toEqual({ x: 0, y: 0, width: 1, height: 1, score: 1 });
  });
});

describe("OpenCV's boxes (Android)", () => {
  it('are taken as they are (origin already top-left)', () => {
    expect(fromTopLeft({ x: 0.1, y: 0.2, width: 0.3, height: 0.4, confidence: 0.7 })).toEqual({
      x: 0.1,
      y: 0.2,
      width: expect.closeTo(0.3),
      height: expect.closeTo(0.4),
      score: 0.7,
    });
  });

  it('are kept inside the frame', () => {
    expect(fromTopLeft({ x: -0.2, y: 0.5, width: 1.5, height: 0.9, confidence: 1 })).toEqual({ x: 0, y: 0.5, width: 1, height: 0.5, score: 1 });
  });
});
