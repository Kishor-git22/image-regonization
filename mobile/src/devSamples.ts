import type { Artwork, ScanResult } from './api';

/**
 * Sample results for previewing the result screen in development builds only (the simulator has
 * no camera to scan with). The artworks are in the local catalog, so their images load from the
 * API in Settings; the last sample points at a missing image to show the failure state.
 */
function artwork(id: string, title: string, source: string, date: string | null, medium: string | null): Artwork {
  return {
    id,
    title,
    date,
    medium,
    imageUrl: `/v1/artworks/${id}/image`,
    source,
    sourceUrl: null,
    creditLine: null,
  };
}

const wheatField = artwork('met:436535', 'Wheat Field with Cypresses', 'The Metropolitan Museum of Art', '1889', 'Oil on canvas');
const irises = artwork('met:436528', 'Irises', 'The Metropolitan Museum of Art', '1890', 'Oil on canvas');
const stack = artwork('aic:111318', 'Stack of Wheat', 'Art Institute of Chicago', '1890–91', 'Oil on canvas');
const vanGogh = { name: 'Vincent van Gogh', life: '1853–1890' };

/** `expected`: text unique to each sample's screen, so tests can tell the samples apart. */
export const DEV_SAMPLES: { name: string; expected: string; result: ScanResult }[] = [
  { name: 'Match', expected: 'Wheat Field with Cypresses', result: { status: 'match', artwork: wheatField, artist: vanGogh, duplicates: [] } },
  {
    name: 'Not sure',
    expected: 'Not sure. Is it one of these?',
    result: {
      status: 'candidates',
      candidates: [
        { artwork: irises, artist: vanGogh },
        { artwork: stack, artist: { name: 'Claude Monet', life: '1840–1926' } },
      ],
    },
  },
  { name: 'No match', expected: 'No match', result: { status: 'no_match', nearest: { artwork: stack, artist: { name: 'Claude Monet', life: '1840–1926' } } } },
  {
    name: 'Image unavailable',
    expected: 'Sample with a missing image',
    result: { status: 'match', artwork: { ...wheatField, id: 'met:0', title: 'Sample with a missing image', imageUrl: '/v1/artworks/met:0/image' }, artist: vanGogh, duplicates: [] },
  },
];
