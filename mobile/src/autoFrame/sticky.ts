import type { Detection } from './detect';
import { moved } from './judge';

/**
 * Sticky Lens (#376): after a firm match, the artwork's label stays on the camera and follows the
 * artwork the finder already tracks, instead of matching every frame again. Each reading only moves
 * the label, so it costs next to nothing; nothing is uploaded until the label is lost.
 */

/** An edge jumping this far (share of the frame) between two readings means a different view, not a move. */
export const JUMP = 0.3;

export interface StickyArtwork {
  id: string;
  title: string;
  artist: string | null;
}

export interface StickyLabel {
  artwork: StickyArtwork;
  /** Where the artwork was last seen; null until the finder reports it (or outside Auto, where nothing tracks). */
  at: Detection | null;
}

/**
 * The label after one finder reading, or null once the artwork is lost: it left the frame for about
 * half a second (`missing`), or the view jumped to somewhere else. A reading with nothing found, while
 * not yet missing, keeps the label where it was: a missed reading or two is normal.
 */
export function follow(label: StickyLabel, detection: Detection | null, missing: boolean): StickyLabel | null {
  if (missing) return null;
  if (!detection) return label;
  if (label.at && moved(label.at, detection) > JUMP) return null;
  return label.at === detection ? label : { ...label, at: detection };
}
