import type { NextConfig } from "next";

// Where the FastAPI backend is, seen from the Next.js server (not the browser).
// Local dev: the API on this machine or in Docker. In compose: http://api:8000.
// Rewrites are resolved at build time, so set it before `next build`.
const API_URL = process.env.API_URL ?? "http://127.0.0.1:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  output: "standalone", // self-contained server for the Docker image
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  experimental: {
    // Proxied API requests: idle-socket timeout (default 30 s). Large uploads and slow
    // OCR responses need more.
    proxyTimeout: 120_000,
  },
  // The browser only ever talks to this origin; the API is proxied behind it. No CORS,
  // and the backend address never reaches the client bundle.
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API_URL}/api/:path*` },
      { source: "/healthz", destination: `${API_URL}/healthz` },
    ];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
