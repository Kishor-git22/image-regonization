import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';

import { UPLOAD_QUALITY } from '../config';
import { cropForFrame, frameIn, prepareForUpload, resizeFor } from '../photo';

const mockSaveAsync = jest.fn(async () => ({ uri: 'file:///small.jpg', width: 1024, height: 768 }));
const mockContext = { resize: jest.fn(), crop: jest.fn(), renderAsync: jest.fn(async () => ({ saveAsync: mockSaveAsync })) };

jest.mock('expo-image-manipulator', () => ({
  SaveFormat: { JPEG: 'jpeg' },
  ImageManipulator: { manipulate: jest.fn(() => mockContext) },
}));

beforeEach(() => jest.clearAllMocks());

describe('resizeFor', () => {
  it('shrinks the longer side to the limit', () => {
    expect(resizeFor(4032, 3024)).toEqual({ width: 1024 });
    expect(resizeFor(3024, 4032)).toEqual({ height: 1024 });
    expect(resizeFor(2000, 2000)).toEqual({ width: 1024 });
  });

  it('leaves a small photo alone, so an old low-resolution camera is not upscaled', () => {
    expect(resizeFor(640, 480)).toBeNull();
    expect(resizeFor(1024, 768)).toBeNull();
  });
});

describe('prepareForUpload', () => {
  it('shrinks and compresses a large camera photo to JPEG', async () => {
    const small = await prepareForUpload({ uri: 'file:///big.jpg', width: 4032, height: 3024 });
    expect(ImageManipulator.manipulate).toHaveBeenCalledWith('file:///big.jpg');
    expect(mockContext.resize).toHaveBeenCalledWith({ width: 1024 });
    expect(mockSaveAsync).toHaveBeenCalledWith({ compress: UPLOAD_QUALITY, format: SaveFormat.JPEG });
    expect(small).toEqual({ uri: 'file:///small.jpg', width: 1024, height: 768 });
  });

  it('still compresses a small photo without resizing it', async () => {
    await prepareForUpload({ uri: 'file:///old-phone.jpg', width: 640, height: 480 });
    expect(mockContext.resize).not.toHaveBeenCalled();
    expect(mockSaveAsync).toHaveBeenCalled();
  });
});

describe('the framing guide', () => {
  it('sits centred in the preview', () => {
    expect(frameIn({ width: 400, height: 800 })).toEqual({ x: 32, y: 160, width: 336, height: 480 });
  });

  it('maps to the same part of a portrait photo that fills a tall screen', () => {
    // A 3024x4032 photo shown "cover" in a 400x800 preview: scaled by 800/4032, 100 px cut each side.
    const view = { width: 400, height: 800 };
    expect(cropForFrame({ width: 3024, height: 4032 }, view, frameIn(view))).toEqual({
      originX: 665,
      originY: 806,
      width: 1694,
      height: 2420,
    });
  });

  it('maps exactly when the photo and preview have the same shape', () => {
    const view = { width: 300, height: 400 };
    expect(cropForFrame({ width: 3000, height: 4000 }, view, { x: 30, y: 40, width: 240, height: 320 })).toEqual({
      originX: 300,
      originY: 400,
      width: 2400,
      height: 3200,
    });
  });

  it('never reaches outside the photo', () => {
    const crop = cropForFrame({ width: 1000, height: 1000 }, { width: 100, height: 100 }, { x: -50, y: -50, width: 300, height: 300 });
    expect(crop).toEqual({ originX: 0, originY: 0, width: 1000, height: 1000 });
  });

  it.each([
    [{ width: 0, height: 100 }, { width: 100, height: 100 }],
    [{ width: 100, height: 100 }, { width: 0, height: 100 }],
  ])('gives no crop for an empty photo or preview', (photo, view) => {
    expect(cropForFrame(photo, view, { x: 0, y: 0, width: 10, height: 10 })).toBeNull();
  });

  it('gives no crop for a frame entirely outside the photo', () => {
    expect(cropForFrame({ width: 100, height: 100 }, { width: 100, height: 100 }, { x: 200, y: 200, width: 10, height: 10 })).toBeNull();
  });
});

describe('prepareForUpload with a crop', () => {
  it('crops to the frame, then shrinks by the crop size', async () => {
    const crop = { originX: 665, originY: 806, width: 1694, height: 2420 };
    await prepareForUpload({ uri: 'file:///big.jpg', width: 3024, height: 4032 }, crop);
    expect(mockContext.crop).toHaveBeenCalledWith(crop);
    expect(mockContext.resize).toHaveBeenCalledWith({ height: 1024 });
  });

  it('does not enlarge a small crop', async () => {
    await prepareForUpload({ uri: 'file:///old.jpg', width: 640, height: 480 }, { originX: 50, originY: 50, width: 500, height: 300 });
    expect(mockContext.crop).toHaveBeenCalled();
    expect(mockContext.resize).not.toHaveBeenCalled();
  });
});
