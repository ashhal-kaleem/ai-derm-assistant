// Entry point. Boots the router once the shell is parsed.
import { start } from "./router.js";

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", start);
} else {
  start();
}
