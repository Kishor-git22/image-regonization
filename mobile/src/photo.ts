import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';

import { UPLOAD_LONG_SIDE, UPLOAD_QUALITY } from './config';

export type Photo = { uri: string; width: number; height: number };
export type Size = { width: number; height: number };
export type Rect = { x: number; y: number; width: number; height: number };
type CropRect = { originX: number; originY: number; width: number; height: number };

/** Share of the preview the framing guide covers; the rest is background the matcher should not see. */
export const FRAME_WIDTH = 0.84;
export const FRAME_HEIGHT = 0.6;

/** The framing guide's rectangle, centred in a preview of the given size. */
export function frameIn(view: Size): Rect {
  const width = Math.round(view.width * FRAME_WIDTH);
  const height = Math.round(view.height * FRAME_HEIGHT);
  return { x: Math.round((view.width - width) / 2), y: Math.round((view.height - height) / 2), width, height };
}

/**
 * The part of the photo that sat inside the frame on screen. The preview fills the screen by
 * scaling the photo up and cutting its edges ("cover"), so the frame is mapped back through
 * that scale and offset, then clamped to the photo.
 */
export function cropForFrame(photo: Size, view: Size, frame: Rect): CropRect | null {
  if (photo.width <= 0 || photo.height <= 0 || view.width <= 0 || view.height <= 0) return null;
  const scale = Math.max(view.width / photo.width, view.height / photo.height);
  const offsetX = (photo.width * scale - view.width) / 2;
  const offsetY = (photo.height * scale - view.height) / 2;
  const left = Math.max(0, Math.round((frame.x + offsetX) / scale));
  const top = Math.max(0, Math.round((frame.y + offsetY) / scale));
  const right = Math.min(photo.width, Math.round((frame.x + frame.width + offsetX) / scale));
  const bottom = Math.min(photo.height, Math.round((frame.y + frame.height + offsetY) / scale));
  if (right - left < 1 || bottom - top < 1) return null;
  return { originX: left, originY: top, width: right - left, height: bottom - top };
}

/** The resize that brings the longer side down to `limit`; null when the photo is already small enough. */
export function resizeFor(width: number, height: number, limit = UPLOAD_LONG_SIDE): { width: number } | { height: number } | null {
  if (Math.max(width, height) <= limit) return null;
  return width >= height ? { width: limit } : { height: limit };
}

/**
 * Crop a camera photo to the framing guide (when given), then shrink and compress it for
 * upload, so the matcher sees the artwork rather than the room, and a scan stays small on a
 * weak network.
 */
export async function prepareForUpload(photo: Photo, crop: CropRect | null = null): Promise<Photo> {
  const context = ImageManipulator.manipulate(photo.uri);
  if (crop) context.crop(crop);
  const size = crop ? resizeFor(crop.width, crop.height) : resizeFor(photo.width, photo.height);
  if (size) context.resize(size);
  const image = await context.renderAsync();
  const result = await image.saveAsync({ compress: UPLOAD_QUALITY, format: SaveFormat.JPEG });
  return { uri: result.uri, width: result.width, height: result.height };
}
