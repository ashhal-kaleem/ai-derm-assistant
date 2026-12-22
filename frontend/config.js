// Deploy-time configuration.
//
// No hostname lives in this repository. At build time the value below is
// replaced with DERMASSIST_API_BASE_URL, so production gets the real backend
// and a local checkout falls back to localhost.
window.DERMASSIST_CONFIG = {
  apiBaseUrl: "__API_BASE_URL__",
};
