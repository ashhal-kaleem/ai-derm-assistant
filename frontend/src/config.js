// Deploy-time configuration.
//
// No hostname lives in this repository. vite.config.js injects the API base
// URL from VITE_API_BASE_URL (or the older DERMASSIST_API_BASE_URL) at build
// time and refuses a production build without it; a local dev server falls
// back to the backend on localhost.
/* global __API_BASE_URL__ */
const injected = typeof __API_BASE_URL__ === "string" ? __API_BASE_URL__ : "";

export const API_BASE_URL = injected || (import.meta.env.DEV ? "http://localhost:8000" : "");
export const API_CONFIGURED = Boolean(API_BASE_URL);
