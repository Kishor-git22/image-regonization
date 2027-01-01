// File paths and photo names never leave the phone in an error message (#404); ordinary words with a "/" stay.
import { withoutPaths } from '../filePaths';

describe('withoutPaths', () => {
  it.each([
    // with folders
    ['open failed: DCIM/Camera/Asha Rao.jpg', 'open failed: [redacted]'],
    ['open failed: My Photos/Asha', 'open failed: [redacted]'],
    ['open failed: photos/asha', 'open failed: [redacted]'],
    ['Could not read Asha Rao/wedding', '[redacted]'], // where the name starts is not known
    ["ENOENT: no such file, open 'DCIM/a.jpg'", 'ENOENT: [redacted]'],
    ['primary:DCIM/Camera/Asha', 'primary:[redacted]'],
    ['bad folder image/Asha', '[redacted]'],
    ['bad folder "My Photos/Asha Rao"', 'bad folder "[redacted]'],
    ['./Asha', '[redacted]'],
    ['com/Asha', '[redacted]'],
    // no folder
    ['Asha Rao.jpg', '[redacted]'],
    ['open failed: Asha Rao (1).HEIC (No such file)', 'open failed: [redacted]'],
    ['no thumbnail: IMG_1.jpeg, tried twice', 'no thumbnail: [redacted]'],
    // absolute: the words before stay
    ['open failed /storage/emulated/0/Asha Rao', 'open failed [redacted]'],
    ["no file '/sdcard/Asha Rao'", "no file '[redacted]"],
    ['path=/sdcard/Asha Rao', 'path=[redacted]'],
    ['gone: file:///sdcard/Asha Rao', 'gone: file:[redacted]'],
    // encoded, once or twice
    ['open failed: primary%3ADCIM%2FAsha', 'open failed: [redacted]'],
    ['gone: DCIM%2fCamera%2fAsha%20Rao', 'gone: [redacted]'],
    ['gone: Asha Rao%252Fwedding', 'gone: [redacted]'],
    ['copy: Asha%2FRao|DCIM/x', 'copy: [redacted]'],
    // like a class name, but a photo
    ['gone: com.asha.jpg', 'gone: [redacted]'],
    ['gone: org.Asha.jpg', 'gone: [redacted]'],
    ['gone: com.asha.Rao.jpg', 'gone: [redacted]'],
    ['gone: com.asha.JPG', 'gone: [redacted]'],
    ['gone: com.asha.Rao.jpg()', 'gone: [redacted]'],
    ['gone: asha.pdf.Rao', 'gone: [redacted]'], // no known first part
    ...['jfif', 'raw', 'CR2', 'nef', 'arw', '3g2', '3gp'].map((ending) => [`gone: Asha Rao.${ending}`, 'gone: [redacted]']),
    // several
    ['rename failed: DCIM/Asha.jpg to Pictures/Rao.jpg', 'rename failed: [redacted]'],
    ['copy: Asha.jpg|DCIM/Rao.png', 'copy: [redacted]'],
    ['a/b failed: Asha Rao.png and /sdcard/x', 'a/b failed: [redacted]'],
    ['line one\nAsha Rao/x\nline three', 'line one\n[redacted]'],
    // a web address does not hide a path
    ['https://host/v1,DCIM/Asha', 'https:[redacted]'],
    ['https://host/v1 then: DCIM/Asha', 'https://host/v1 then: [redacted]'],
    ['https://host/photos/Asha.jpg', 'https:[redacted]'],
    ['GET https://api.test/logo.png failed', 'GET https:[redacted]'],
  ])('cuts %p', (text, expected) => {
    expect(withoutPaths(text)).toBe(expected);
  });

  it.each([
    '',
    'Camera failed',
    'the ratio a/b is 0.5',
    'no camera and/or light, 1/2 tries',
    'size 1920/1080 at 29.97/1 (N/A), I/O error, TCP/IP',
    'SIGSEGV / SEGV_MAPERR',
    'expected image/jpeg, got "image/*" or text/plain.',
    'androidx.camera.core.CameraX at CameraX.java',
    'Failed resolution of: Lcom/facebook/react/ReactActivity;',
    'no class [Ljava/lang/String;',
    'dlopen failed: library "libArtLensFrameFinder.so" not found',
    'java.util.zip.ZipException: invalid stored block lengths',
    'NoClassDefFoundError android.graphics.pdf.PdfRenderer',
    'no view manager in class com.horcrux.svg.SvgView',
    "Attempt to invoke virtual method 'int android.graphics.pdf.PdfRenderer.getPageCount()' on a null object",
    'no class org/json/JSONObject or okhttp3/OkHttpClient',
    'expected true/false or yes/no, at 5 km/h',
    'type image%2Fjpeg, 50% off, 100%25',
    'response.json is not a function',
    'GET https://api.example/v1/scan failed (https://api.example/v1/health).',
    'a?.b is undefined? yes, at line 12:30',
  ])('keeps %p', (text) => {
    expect(withoutPaths(text)).toBe(text);
  });

  it('stays fast on long messages made to be slow', () => {
    const start = performance.now();
    for (const part of ['a', 'a/', '/', '.jp', 'a ', '1.', '1/', '(', ')', "'", 'L', 'java/', 'java/a', 'https://', 'https://a,', 'x=', ':', '%25', '%2F', 'com.', 'com.a', '.a', '.zip']) {
      withoutPaths(part.repeat(20_000));
      withoutPaths(`${part.repeat(20_000)}/!`);
      withoutPaths(`java/${part.repeat(20_000)}`);
      withoutPaths(`com.zip${part.repeat(20_000)}`);
    }
    expect(performance.now() - start).toBeLessThan(1000);
  });
});
