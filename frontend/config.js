// Deploy-time configuration.
//
// No hostname lives in this repository. build.js replaces __API_BASE_URL__ with
// the value of DERMASSIST_API_BASE_URL when the site is built, so production
// gets the real backend and a local checkout falls back to localhost.
window.DERMASSIST_CONFIG = {
  apiBaseUrl: "__API_BASE_URL__",
};
