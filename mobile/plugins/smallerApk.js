const { withGradleProperties } = require('expo/config-plugins');

/**
 * Settings that make the website's Android download smaller (#490).
 * Compressed native libraries are for this directly downloaded APK only: Google Play compresses
 * downloads itself and wants them uncompressed, so turn that one off for a Play Store build.
 */
const SETTINGS = {
  'expo.useLegacyPackaging': 'true', // compress the native libraries
  'android.enableShrinkResourcesInReleaseBuilds': 'true', // leave out resources nothing uses
  'expo.gif.enabled': 'false', // leave out the GIF animation library: artwork images are JPEG or PNG
};

module.exports = (config) =>
  withGradleProperties(config, (result) => {
    result.modResults = [
      ...result.modResults.filter((item) => !(item.type === 'property' && item.key in SETTINGS)),
      ...Object.entries(SETTINGS).map(([key, value]) => ({ type: 'property', key, value })),
    ];
    return result;
  });
