import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { generateIcons } from "./scripts/generate-icons.mjs";

// The API base URL is deploy-time configuration: no hostname lives in this
// repository. VITE_API_BASE_URL is the name going forward;
// DERMASSIST_API_BASE_URL is still honoured because the Vercel project was
// configured with it for the previous static build.
export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, process.cwd(), "");
  let apiBaseUrl = (env.VITE_API_BASE_URL || env.DERMASSIST_API_BASE_URL || "").trim();

  // CI only checks that the site compiles; it never serves the result, and the
  // real origin is a deploy secret it should not need. A placeholder keeps
  // that check honest without weakening the deploy-time failure below:
  // Vercel does not set GITHUB_ACTIONS, so a deployment missing the variable
  // still fails its build.
  if (!apiBaseUrl && process.env.GITHUB_ACTIONS) {
    apiBaseUrl = "https://api.example.invalid";
  }

  // Vercel preview deployments build in production mode, but the API env
  // var is set for Production only, so every branch preview failed its
  // build (and emailed about it). A preview talking to the production
  // backend is the useful behaviour anyway - the backend CORS regex
  // already covers this project's preview aliases - and the origin is
  // public, it ships in the production bundle. Production itself still
  // fails below when the variable is missing.
  if (!apiBaseUrl && process.env.VERCEL_ENV === "preview") {
    apiBaseUrl = "https://ai-derm-assistant-api.vercel.app";
  }

  // A production build without the API URL would deploy green and fail every
  // scan in the visitor's browser. Fail the build instead, where it is seen.
  // Previewing an already-built dist/ is not a build, so it is exempt.
  if (command === "build" && mode === "production" && !apiBaseUrl) {
    throw new Error(
      "VITE_API_BASE_URL is not set. Set it (or DERMASSIST_API_BASE_URL) to the backend origin before building for production."
    );
  }

  return {
    plugins: [
      react(),
      {
        // PWA icons are generated, not committed (text-only push path).
        // buildStart runs however Vite is invoked, unlike npm hooks,
        // which the Vercel build command bypasses.
        name: "dermassist-icons",
        buildStart() {
          generateIcons();
        },
      },
    ],
    define: {
      __API_BASE_URL__: JSON.stringify(apiBaseUrl),
    },
  };
});
