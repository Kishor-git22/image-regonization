import { type Artwork, imageSource } from './api';
import { features } from './features';
import type { Settings } from './settings';

/**
 * Width of the first image a result shows. About 60 KB instead of the 0.5–3 MB original;
 * the full image loads only when asked for. Switched by EXPO_PUBLIC_SMALL_IMAGES.
 */
export const RESULT_IMAGE_WIDTH = 600;

export function resultImage(
  settings: Settings,
  artwork: Artwork,
  device: Record<string, string>,
  full: boolean,
): { uri: string; headers: Record<string, string> } {
  const source = imageSource(settings, artwork, device);
  if (full || !features.smallImages) return source;
  return { ...source, uri: `${source.uri}?w=${RESULT_IMAGE_WIDTH}` };
}

/** Whether the result screen should offer a "full size" tap. */
export function offersFullSize(): boolean {
  return features.smallImages;
}
