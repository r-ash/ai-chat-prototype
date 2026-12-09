import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the FastAPI app runs on :8000 (`uv run dev`); Vite proxies the API to it,
// so the browser sees one origin and there is no CORS to configure.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/chat": "http://127.0.0.1:8000",
    },
  },
});
