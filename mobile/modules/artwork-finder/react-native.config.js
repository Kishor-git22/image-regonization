// Lets React Native autolinking find this local package's iOS code. There is no Android code yet:
// an Android build leaves the module out, and the app sends every scan to the server.
module.exports = {
  dependency: {
    platforms: {
      ios: {},
      android: null,
    },
  },
};
