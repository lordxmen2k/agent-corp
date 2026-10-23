/**
 * Downloads must work when the API is protected.
 *
 * v2.2.88. A browser's `<a href>` cannot send a header. So when the API
 * key is required, every plain download link 401s -- the customer sees
 * a broken download instead of their file, and the product looks broken
 * rather than protected.
 *
 * So the bytes are fetched WITH the key and handed to the browser as a
 * blob. These tests cover the part that can be tested without a DOM:
 * the fetch itself (the URL and the header), and the path the contract
 * says to fetch.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  api,
  deliverableBytes,
  servedVersionPath,
} from "../src/v2/lib/api.ts";

/** Replace fetch for the duration of one call. */
async function withFetch(
  handler: (url: string, init: RequestInit | undefined) => void,
  run: () => Promise<void>,
): Promise<void> {
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    handler(String(input), init);
    return new Response("bytes", {
      status: 200,
      headers: { "Content-Type": "application/octet-stream" },
    });
  }) as typeof fetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
  }
}

/**
 * The API key lives in sessionStorage, which Node does not have -- so a
 * minimal window is stubbed for the duration of the test.
 */
function withKey(key: string): void {
  const store = new Map<string, string>();
  if (key) store.set("agent-corp.api-key", key);
  (globalThis as unknown as { window: unknown }).window = {
    sessionStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    },
  };
}

test("a download carries the API key", async () => {
  withKey("secret-key");
  await withFetch(
    (url, init) => {
      assert.equal(
        url,
        "/api/companies/c1/deliverables/raw?path=jobs%2Fjob-9%2Findex.html",
      );
      const headers = (init?.headers || {}) as Record<string, string>;
      assert.equal(headers["X-API-Key"], "secret-key");
    },
    async () => {
      await deliverableBytes("c1", "jobs/job-9/index.html");
    },
  );
});

test("an open API needs no key", async () => {
  withKey("");
  await withFetch(
    (_url, init) => {
      const headers = (init?.headers || {}) as Record<string, string>;
      assert.equal(headers["X-API-Key"], undefined);
    },
    async () => {
      await deliverableBytes("c1", "jobs/job-9/index.html");
    },
  );
});

test("a refused download says so", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: "this API needs an API key" }), {
      status: 401,
      statusText: "Unauthorized",
      headers: { "Content-Type": "application/json" },
    })) as typeof fetch;
  try {
    await assert.rejects(
      () => deliverableBytes("c1", "jobs/job-9/index.html"),
      (e: unknown) => {
        assert.equal((e as { status: number }).status, 401);
        return true;
      },
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("the contract's path is used, not the dashboard's guess", () => {
  const version = {
    version: 1,
    snapshot: "/x",
    live: false,
    files: [{ path: "index.html", bytes: 1, workspace_path: "jobs/job-9/.versions/v1/index.html" }],
  };
  assert.equal(
    servedVersionPath("job-9", version, version.files[0]),
    "jobs/job-9/.versions/v1/index.html",
  );
});

test("the derived path is the fallback for a server that sends no path", () => {
  const version = {
    version: 1,
    snapshot: "/x",
    live: false,
    files: [{ path: "assets/app.js", bytes: 1 }],
  };
  assert.equal(
    servedVersionPath("job-9", version, version.files[0]),
    "jobs/job-9/.versions/v1/assets/app.js",
  );
});
