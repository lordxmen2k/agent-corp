/**
 * The v2 API client: the paths it calls, the bodies it sends, and the
 * refusals it does not swallow.
 *
 * These run on Node's built-in test runner -- no extra dependency, no
 * browser. The client is plain TypeScript, so it can be imported
 * directly.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { api, ApiError, errorDetail, versionFilePath } from "../src/v2/lib/api.ts";

type Fake = { status: number; body: string; statusText?: string };

/** Replace fetch for the duration of one call. */
async function withFetch(
  handler: (url: string, init: RequestInit | undefined) => Fake,
  run: () => Promise<void>,
): Promise<void> {
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const r = handler(String(input), init);
    return new Response(r.body, {
      status: r.status,
      statusText: r.statusText ?? "",
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
  }
}

// ---- the error body -------------------------------------------------------

test("errorDetail reads FastAPI's {detail: ...}", () => {
  assert.equal(errorDetail('{"detail":"describe what you want changed"}'), "describe what you want changed");
});

test("errorDetail unwraps the runtime's answer inside the control plane's", () => {
  // The control plane forwards the company runtime's body verbatim, so
  // the detail arrives as a JSON string inside a JSON string.
  const body = JSON.stringify({
    detail: JSON.stringify({ detail: "the job is still running -- wait for it to ship" }),
  });
  assert.equal(errorDetail(body), "the job is still running -- wait for it to ship");
});

test("errorDetail falls back to the raw body", () => {
  assert.equal(errorDetail("upstream exploded"), "upstream exploded");
  assert.equal(errorDetail(""), "");
});

test("a refusal keeps its status code and the kernel's words", async () => {
  await withFetch(
    () => ({
      status: 409,
      statusText: "Conflict",
      body: JSON.stringify({ detail: "the job is still running -- wait for it to ship before asking for a change" }),
    }),
    async () => {
      await assert.rejects(
        () => api.createThreadChange("t1", { text: "make it blue", kind: "change" }),
        (e: unknown) => {
          assert.ok(e instanceof ApiError);
          assert.equal((e as ApiError).status, 409);
          assert.match((e as ApiError).detail, /still running/);
          assert.match((e as ApiError).message, /^409 Conflict: /);
          return true;
        },
      );
    },
  );
});

test("an empty request is a 400, and it says so", async () => {
  await withFetch(
    () => ({ status: 400, statusText: "Bad Request", body: JSON.stringify({ detail: "describe what you want changed" }) }),
    async () => {
      await assert.rejects(
        () => api.createThreadChange("t1", { text: "", kind: "change" }),
        (e: unknown) => {
          assert.ok(e instanceof ApiError);
          assert.equal((e as ApiError).status, 400);
          return true;
        },
      );
    },
  );
});

// ---- the endpoints --------------------------------------------------------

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

function withoutWindow(): void {
  delete (globalThis as unknown as { window?: unknown }).window;
}

test("the provider surface is the control plane's, and it carries the API key", async () => {
  withKey("secret-key");
  try {
    await withFetch(
      (url, init) => {
        assert.equal(url, "/api/v2/providers");
        const headers = (init?.headers || {}) as Record<string, string>;
        assert.equal(headers["X-API-Key"], "secret-key");
        return {
          status: 200,
          body: JSON.stringify({
            providers: [
              {
                provider: "minimax",
                platform_key: true,
                companies: 1,
                models: [{ model_id: "MiniMax-M3", capability: "reasoning", enabled: true }],
                companies_with_key: ["cd08aa95e7e7"],
              },
            ],
            any_provider_ready: true,
          }),
        };
      },
      async () => {
        const r = await api.providers();
        assert.equal(r.providers.length, 1);
        assert.equal(r.providers[0].provider, "minimax");
        assert.equal(r.providers[0].platform_key, true);
        assert.equal(r.providers[0].companies, 1);
        assert.equal(r.providers[0].models[0].model_id, "MiniMax-M3");
        assert.equal(r.providers[0].companies_with_key[0], "cd08aa95e7e7");
        assert.equal(r.any_provider_ready, true);
      },
    );
  } finally {
    withoutWindow();
  }
});

test("a provider surface that is not deployed yet answers 404, and says so", async () => {
  await withFetch(
    () => ({ status: 404, statusText: "Not Found", body: JSON.stringify({ detail: "not found" }) }),
    async () => {
      await assert.rejects(
        () => api.providers(),
        (e: unknown) => {
          assert.ok(e instanceof ApiError);
          assert.equal((e as ApiError).status, 404);
          return true;
        },
      );
    },
  );
});

test("the score endpoint is the thread's", async () => {
  await withFetch(
    (url) => {
      assert.equal(url, "/api/v2/threads/t1/score");
      return {
        status: 200,
        body: JSON.stringify({
          score: 0.82,
          max_score: 1,
          band: "strong",
          criteria: [{ name: "clarity", score: 0.9, max: 1 }],
          scored: true,
        }),
      };
    },
    async () => {
      const s = await api.threadScore("t1");
      assert.equal(s.score, 0.82);
      assert.equal(s.band, "strong");
      assert.equal(s.criteria.length, 1);
      assert.equal(s.scored, true);
    },
  );
});

test("an unscored job says so instead of scoring zero", async () => {
  await withFetch(
    () => ({
      status: 200,
      body: JSON.stringify({
        score: null,
        max_score: 1,
        band: "",
        criteria: [],
        scored: false,
      }),
    }),
    async () => {
      const s = await api.threadScore("t1");
      assert.equal(s.scored, false);
      assert.equal(s.score, null);
    },
  );
});

test("the auth key endpoint is the control plane's", async () => {
  await withFetch(
    (url) => {
      assert.equal(url, "/api/v2/auth/key");
      return { status: 200, body: JSON.stringify({ key: "secret-key", auth_required: true }) };
    },
    async () => {
      const s = await api.authKey();
      assert.equal(s.key, "secret-key");
      assert.equal(s.auth_required, true);
    },
  );
});

test("a change request is sent as a change, a question as a question", async () => {
  const sent: { kind?: string; text?: string }[] = [];
  await withFetch(
    (url, init) => {
      assert.equal(url, "/api/v2/threads/t1/changes");
      assert.equal(init?.method, "POST");
      const body = JSON.parse(String(init?.body || "{}"));
      sent.push(body);
      return {
        status: 200,
        body: JSON.stringify({ change_request: { id: "c1" }, version: 2, action: "revision dispatched" }),
      };
    },
    async () => {
      await api.createThreadChange("t1", { text: "make it blue", kind: "change" });
      await api.createThreadChange("t1", { text: "what font is this?", kind: "question" });
    },
  );
  assert.deepEqual(sent, [
    { text: "make it blue", kind: "change" },
    { text: "what font is this?", kind: "question" },
  ]);
});

test("the changes endpoint asks for the thread's changes", async () => {
  await withFetch(
    (url) => {
      assert.equal(url, "/api/v2/threads/t1/changes");
      return {
        status: 200,
        body: JSON.stringify({
          task_id: "job-9",
          changes: [],
          versions: [{ version: 1, snapshot: "/x/v1", live: true, files: [] }],
        }),
      };
    },
    async () => {
      const r = await api.threadChanges("t1");
      assert.equal(r.task_id, "job-9");
      assert.equal(r.versions.length, 1);
      assert.equal(r.versions[0].live, true);
    },
  );
});

// ---- the version files ----------------------------------------------------

test("a superseded version stays downloadable next to the live one", () => {
  const live = { version: 2, snapshot: "/x", live: true, files: [{ path: "index.html", bytes: 1 }] };
  const old = { version: 1, snapshot: "/x", live: false, files: [{ path: "assets/app.js", bytes: 1 }] };
  assert.equal(versionFilePath("job-9", live, "index.html"), "jobs/job-9/index.html");
  assert.equal(versionFilePath("job-9", old, "assets/app.js"), "jobs/job-9/.versions/v1/assets/app.js");
});
