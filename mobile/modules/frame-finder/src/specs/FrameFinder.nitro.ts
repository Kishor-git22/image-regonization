import type { HybridObject, UInt64 } from 'react-native-nitro-modules';

/**
 * One four-sided shape the phone found, as Apple Vision reports it: shares (0–1) of the frame,
 * origin at the BOTTOM-left, as the axis-aligned box around the shape. JavaScript flips it.
 */
export interface FoundRectangle {
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
}

/** The phone's own rectangle finder (Apple Vision on iOS; nothing yet on Android). */
export interface FrameFinder extends HybridObject<{ ios: 'swift'; android: 'kotlin' }> {
  /**
   * Find up to 8 four-sided shapes in one camera frame. `bufferPointer` is the frame's native buffer
   * (a CVPixelBufferRef on iOS); the caller releases it afterwards. `orientation` is the frame's
   * VisionCamera orientation ('up', 'down', 'left', 'right'). Runs on the camera thread.
   */
  findRectangles(bufferPointer: UInt64, orientation: string): FoundRectangle[];
}
