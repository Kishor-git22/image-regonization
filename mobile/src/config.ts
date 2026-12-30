// Limits chosen for weak gallery networks (2G/EDGE to 5G); see docs/MASTER_PLAN.md, "Hard conditions".

/**
 * Longest side of the photo sent to the API. In a test on 1,200 photos, 768 px was recognised as
 * well as 1024 px and is about 37% smaller to send (#349).
 */
export const UPLOAD_LONG_SIDE = 768;
/** JPEG quality for uploads: about 60 KB at 768 px, instead of the camera's 3–8 MB. At 0.5 the same test gave a wrong match. */
export const UPLOAD_QUALITY = 0.6;
/** One attempt may take this long before it is abandoned; generous for 2G/EDGE. */
export const REQUEST_TIMEOUT_MS = 45_000;
/** Attempts in total for a scan that fails on the network or the server (never for a 4xx). */
export const MAX_ATTEMPTS = 3;
/** Wait before the second attempt; doubled before each later one. */
export const RETRY_BASE_MS = 1_500;
/** Issued keys are 43 characters; anything shorter than this can't be one, so the app refuses it early. */
export const MIN_API_KEY_LENGTH = 32;
