import type { HybridObject, UInt64 } from 'react-native-nitro-modules';

/**
 * One four-sided shape the phone found, as the axis-aligned box around it, in shares (0–1) of the frame.
 * Where the origin is depends on the method: see each one.
 */
export interface FoundRectangle {
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
}

/** The phone's own rectangle finder: Apple Vision on iOS, OpenCV on Android. */
export interface FrameFinder extends HybridObject<{ ios: 'swift'; android: 'kotlin' }> {
  /**
   * Find up to 8 four-sided shapes in one camera frame. `bufferPointer` is the frame's native buffer
   * (a CVPixelBufferRef on iOS); the caller releases it afterwards. `orientation` is the frame's
   * VisionCamera orientation ('up', 'down', 'left', 'right'). Runs on the camera thread.
   */
  findRectangles(bufferPointer: UInt64, orientation: string): FoundRectangle[];

  /**
   * Android: find up to 8 four-sided shapes in the frame's brightness plane (`luma`, `width` x `height`,
   * `bytesPerRow` bytes per row) with OpenCV, on the phone. Boxes are shares (0–1) of the frame with the
   * origin at the TOP-left. Returns nothing on iOS (it uses `findRectangles`).
   */
  findRectanglesInLuma(luma: ArrayBuffer, width: number, height: number, bytesPerRow: number): FoundRectangle[];
}
