import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import App from './App';

/**
 * LumiGreet PWA entry point.
 *
 * The whole client is one React tree served from the same origin as the API
 * (Caddy terminates TLS in front of both), so requests use relative URLs and
 * the session cookie is first-party by construction.
 */

const container = document.getElementById('root');

if (!container) {
  throw new Error('LumiGreet: #root is missing from index.html');
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

/**
 * The service worker is registered on every load, not only in production, so
 * that the install path and the push path behave the same under the end-to-end
 * tests. It caches the static shell only: no API response, no post body, no
 * invite token is ever written to the cache.
 */
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch((error: unknown) => {
      // An offline-capable shell is a nicety, never a hard requirement.
      console.warn('LumiGreet: service worker registration failed', error);
    });
  });
}
