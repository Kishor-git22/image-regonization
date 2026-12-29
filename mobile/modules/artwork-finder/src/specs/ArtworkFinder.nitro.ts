import type { HybridObject } from 'react-native-nitro-modules';

/** The artwork whose picture is closest to a photo. */
export interface ClosestArtwork {
  id: string;
  /** How close, up to 1. */
  similarity: number;
  /** How far ahead of the next artwork it is. */
  lead: number;
}

/** Recognises an artwork from a photo on the phone itself. iOS only for now. */
export interface ArtworkFinder extends HybridObject<{ ios: 'swift' }> {
  /**
   * Get ready with the files in `folder` (a file:// address): `model.mlpackage` and `catalogue.bin`.
   * Gives the number of artworks. Fails when a file is missing or broken, or when the two do not
   * belong together.
   */
  open(folder: string): Promise<number>;

  /** The artwork closest to the photo at `uri` (a file:// address). Fails before `open` has finished. */
  find(uri: string): Promise<ClosestArtwork>;
}
