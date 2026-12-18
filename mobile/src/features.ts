/**
 * Feature switches, read when the app is built. Set a variable to `false` in `mobile/.env` to
 * turn its feature off; any other value, or leaving it out, keeps it on.
 *
 *   EXPO_PUBLIC_OFFLINE_QUEUE=false   no wait-for-signal queue: a failed scan only shows an error
 *   EXPO_PUBLIC_SMALL_IMAGES=false    results load the full original image straight away
 *   EXPO_PUBLIC_FRAME_MODES=false     one fixed frame, no Portrait / Landscape buttons
 *   EXPO_PUBLIC_AUTO_FRAME=false      no Auto button: the frame never fits itself to the artwork
 *   EXPO_PUBLIC_AUTO_CAPTURE=false    in Auto, the visitor always taps the shutter themselves
 *   EXPO_PUBLIC_GALLERIES=false       no Gallery button: no map of galleries and their events
 *   EXPO_PUBLIC_GALLERY_UPLOADS=false no Add artworks button: galleries can be browsed but not changed
 *   EXPO_PUBLIC_STICKY_LENS=false     a match opens the result screen at once, with no label on the camera
 *
 * EXPO_PUBLIC_ values are built into the app, so they are switches, never secrets.
 */

export function enabled(value: string | undefined): boolean {
  return value?.trim().toLowerCase() !== 'false';
}

export const features = {
  // Expo only inlines EXPO_PUBLIC_ variables written out in full like this.
  offlineQueue: enabled(process.env.EXPO_PUBLIC_OFFLINE_QUEUE),
  smallImages: enabled(process.env.EXPO_PUBLIC_SMALL_IMAGES),
  frameModes: enabled(process.env.EXPO_PUBLIC_FRAME_MODES),
  autoFrame: enabled(process.env.EXPO_PUBLIC_AUTO_FRAME),
  autoCapture: enabled(process.env.EXPO_PUBLIC_AUTO_CAPTURE),
  galleries: enabled(process.env.EXPO_PUBLIC_GALLERIES),
  galleryUploads: enabled(process.env.EXPO_PUBLIC_GALLERY_UPLOADS),
  stickyLens: enabled(process.env.EXPO_PUBLIC_STICKY_LENS),
};
