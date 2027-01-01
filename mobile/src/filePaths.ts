/**
 * Takes file paths and photo names out of error messages (#404), for JavaScript errors and Android crashes alike.
 *
 * A file's name can hold spaces and almost any mark, so nothing shows where it ends: from a path on, the rest
 * of the message goes. Where it starts is as unclear ("open failed: My Photos/Asha Rao.jpg"), so the cut starts
 * after the last mark a file name on Android's shared storage can't hold, or at the start of the message.
 * Too much may go; the error's type and stack frames still say what failed.
 * Words are checked one at a time with simple patterns, so a long message can't make this slow.
 */
const REDACTED = '[redacted]';
/** Marks that can't be in a file name on Android's shared storage, so a name starts after the last one. */
const NOT_IN_NAMES = /[:"<>|\n]/;
/** "/sdcard", also in quotes, brackets or after "path=": the path's start is certain, so the words before it stay. */
const ABSOLUTE = /^(?:[\w.]{1,40}=)?["'`([{<]{0,3}\//;
/** A photo, video, sound or document, with or without a folder. Not json or html: "response.json is not a function". */
const USER_FILE =
  /\.(?:jpe?g|png|webp|gif|hei[cf]|avif|bmp|tiff?|jfif|svg|dng|raw|cr2|nef|arw|mp4|m4[av]|mov|3gpp?|3g2|mkv|webm|avi|mp3|wav|aac|ogg|opus|pdf|txt|csv|docx?|xlsx?|pptx?|zip|vcf)(?![a-z0-9])/i;
/** "/", also as an encoded address writes it: %2F, or %252F when encoded twice. */
const SLASH = /\/|%(?:25){0,5}2f/i;
const ALL_SLASHES = new RegExp(SLASH, 'gi');
/** A Java class, such as java.util.zip.ZipException, or its method with "(": a package can be named like a file's ending. */
const CLASS =
  /^(?:javax?|kotlinx?|androidx?|dalvik|com|org|io|net|expo|okhttp3|okio)(?:\.[a-z][a-z0-9_]{0,40}){1,10}\.[A-Z][\w$]{0,100}(?:\.[a-z]\w{0,60}\()?$/;
const WEB_ADDRESS = /https?:\/\/[^\s"'<>,;|]*/gi;
const EDGES = /^["'`([{<]{1,3}|["'`)\]}>.,;:!?]{1,3}$/g;
/** Words with a "/" that are not paths. Short lists on purpose: a folder can have any other name. */
const HARMLESS = [
  /^\/$/, // "SIGSEGV / SEGV_MAPERR"
  /^\w\/\w$/, // a/b, N/A, I/O
  /^\d{1,5}(?:\.\d{1,5})?\/\d{1,5}(?:\.\d{1,5})?$/, // 1/2, 1920/1080
  /^(?:and\/or|on\/off|read\/write|input\/output|width\/height|client\/server|true\/false|yes\/no|km\/h|TCP\/IP)$/i,
  /^(?:image|video|audio|text|application)\/\*$/,
  /^image\/(?:jpe?g|png|webp|gif|hei[cf]|avif|svg\+xml)$/,
  /^(?:video\/(?:mp4|avc|hevc|av01|3gpp)|audio\/(?:mpeg|mp4a-latm)|multipart\/form-data)$/,
  /^(?:text\/(?:plain|html|css|csv)|application\/(?:json|octet-stream|pdf|zip|javascript))$/,
  // A class in Java's own form: java/lang/String, Lcom/facebook/react/ReactActivity;
  /^\[{0,2}L?(?:javax?|kotlinx?|androidx?|dalvik|okhttp3|org\/json|com\/(?:facebook|google|margelo|mrousavy)|expo\/modules|io\/github\/kishorgit22)\/(?:[a-z]\w{0,60}\/){0,10}[A-Z][\w$]{0,100}$/,
];

/** A class name, but not com.asha.JPG: its last part must not be a file's ending. */
function isClass(word: string): boolean {
  const name = word.replace(EDGES, '');
  return CLASS.test(name) && !USER_FILE.test(name.slice(name.lastIndexOf('.')));
}

function isPath(word: string): boolean {
  if (USER_FILE.test(word)) return !isClass(word);
  if (!SLASH.test(word)) return false;
  const rest = word.replace(WEB_ADDRESS, '').replace(ALL_SLASHES, '/').replace(EDGES, '');
  return rest.includes('/') && !HARMLESS.some((pattern) => pattern.test(rest));
}

/** The message up to the first file path or photo name, which is replaced with "[redacted]" together with all after it. */
export function withoutPaths(text: string): string {
  for (const { 0: word, index } of text.matchAll(/\S+/g)) {
    if (!isPath(word)) continue;
    const first = Math.min(...[word.search(SLASH), word.search(USER_FILE)].filter((at) => at >= 0));
    let start = index + first;
    if (!ABSOLUTE.test(word)) {
      while (start > 0 && !NOT_IN_NAMES.test(text[start - 1])) start -= 1;
      while (/\s/.test(text[start])) start += 1;
    }
    return text.slice(0, start) + REDACTED;
  }
  return text;
}
