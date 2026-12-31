/**
 * The visitor's choice about error reports (#405), kept on this phone.
 *
 * "Off" is an empty file in the app's private folder, so it can be read at once, before the reporter
 * starts, and cannot be damaged into another answer. No file means the choice was never changed: on.
 * If the folder can't be read, the answer is off: ArtLens never sends a report when it isn't sure.
 */
import { File, Paths } from 'expo-file-system';

const offFile = () => new File(Paths.document, 'error-reports-off');

export function reportsAllowed(): boolean {
  try {
    return Paths.document.exists && !offFile().exists;
  } catch {
    return false;
  }
}

/** Save the choice. Throws when the phone could not keep it. */
export function saveReportsAllowed(allowed: boolean): void {
  const file = offFile();
  if (allowed) {
    if (file.exists) file.delete();
  } else if (!file.exists) {
    file.create();
  }
  if (reportsAllowed() !== allowed) throw new Error('The choice about error reports was not kept');
}
