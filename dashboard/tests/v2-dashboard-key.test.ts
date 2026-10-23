/**
 * THE DASHBOARD'S API KEY IS A FIXTURE, NOT A CHORE.
 *
 * The control plane's API is behind a key when one is configured, and
 * the ONE secrets file (config/secrets.env) is where that key lives.
 * The dashboard's OWN SERVER sends it: its nginx reads the file when
 * the container starts and SETS the X-API-Key header of every /api
 * call. So the browser never has to be given the key.
 *
 * These tests cover the two halves of that:
 *
 *   1. the shipped nginx config really does SET the header (and does
 *      not pass the browser's through, and does not lose nginx's own
 *      variables on the way);
 *   2. the rendering step really does read the key out of a KEY=VALUE
 *      secrets file -- quoted values, CRLF files, a file that is not
 *      there at all.
 *
 * The rendering step is the SHIPPED entrypoint script, run as it runs
 * in the container. It needs a POSIX shell; when there is none (a bare
 * Windows box with neither Git Bash nor WSL) the test says so out loud
 * instead of quietly passing.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  existsSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const ROOT = resolve(DASHBOARD, "..");
const TEMPLATE = join(DASHBOARD, "nginx.conf");
const ENTRYPOINT = join(DASHBOARD, "entrypoint.sh");
const DOCKERFILE = join(DASHBOARD, "Dockerfile");
const COMPOSE = join(ROOT, "docker-compose.yml");

/** A key that looks like a real one and is NOT one. */
const KEY = "0123456789abcdef0123456789abcdef0123456789abcdef";
const HEADER = `proxy_set_header X-API-Key "${KEY}";`;

// ---- the shell -------------------------------------------------------------

type ShellKind = "posix" | "msys" | "wsl";
interface Shell {
  cmd: string;
  kind: ShellKind;
}

/** What kind of POSIX is this shell? */
function probe(cmd: string): ShellKind | null {
  const r = spawnSync(cmd, ["-c", "uname -a"], { encoding: "utf8", timeout: 20000 });
  if (r.error || r.status !== 0) return null;
  const out = String(r.stdout || "");
  if (/MINGW|MSYS|CYGWIN/i.test(out)) return "msys";
  if (/microsoft/i.test(out)) return "wsl";
  if (/Linux|Darwin/i.test(out)) return "posix";
  return null;
}

/**
 * Find a shell that can run the entrypoint.
 *
 * Git Bash comes first on Windows (it takes a Windows path as it is),
 * then whatever is on the PATH, then WSL (which needs the path
 * translated).
 */
function findShell(): Shell | null {
  const candidates: string[] = [];
  if (process.platform === "win32") {
    const pf = process.env.ProgramFiles || "C:\\Program Files";
    const pf86 = process.env["ProgramFiles(x86)"] || "C:\\Program Files (x86)";
    candidates.push(join(pf, "Git", "bin", "bash.exe"));
    candidates.push(join(pf86, "Git", "bin", "bash.exe"));
    candidates.push("sh", "bash");
    candidates.push(
      join(process.env.SystemRoot || "C:\\Windows", "System32", "bash.exe"),
    );
  } else {
    candidates.push("sh", "bash");
  }
  for (const cmd of candidates) {
    const kind = probe(cmd);
    if (kind) return { cmd, kind };
  }
  return null;
}

/** A path the shell can open. */
function toShellPath(p: string, kind: ShellKind): string {
  if (kind === "posix") return p;
  const win = p.replace(/\\/g, "/");
  if (kind === "msys") return win; // C:/... opens fine in MSYS
  const m = /^([A-Za-z]):\/(.*)$/.exec(win); // WSL: C:/x -> /mnt/c/x
  return m ? `/mnt/${m[1].toLowerCase()}/${m[2]}` : win;
}

// ---- the rendering step ----------------------------------------------------

interface Rendered {
  ok: boolean;
  config: string;
  stderr: string;
}

/**
 * Run the SHIPPED entrypoint the way the container runs it: read the
 * key out of a secrets file and write the nginx config with it.
 *
 * `secrets` is the contents of the secrets file, or null for a file
 * that is not there.
 */
function render(secrets: string | null): Rendered {
  const shell = findShell();
  if (!shell) throw new Error("no POSIX shell is available on this machine");
  const dir = mkdtempSync(join(tmpdir(), "agent-corp-key-"));
  try {
    const secretsPath = join(dir, "secrets.env");
    if (secrets !== null) writeFileSync(secretsPath, secrets, "utf8");
    const outPath = join(dir, "default.conf");
    // The script is copied with its CRs stripped, exactly as the
    // Dockerfile installs it: a checkout on Windows gives it CRLF
    // endings, and a shell script with CRLF endings does not run.
    const scriptPath = join(dir, "entrypoint.sh");
    writeFileSync(
      scriptPath,
      readFileSync(ENTRYPOINT, "utf8").replace(/\r\n/g, "\n"),
      "utf8",
    );
    const env = {
      ...process.env,
      AGENT_CORP_SECRETS_FILE: toShellPath(secretsPath, shell.kind),
      AGENT_CORP_NGINX_TEMPLATE: toShellPath(TEMPLATE, shell.kind),
      AGENT_CORP_NGINX_OUTPUT: toShellPath(outPath, shell.kind),
    };
    const r = spawnSync(
      shell.cmd,
      ["-c", `'${toShellPath(scriptPath, shell.kind)}' --render-only`],
      { env, encoding: "utf8", timeout: 60000 },
    );
    return {
      ok: r.status === 0,
      config: existsSync(outPath) ? readFileSync(outPath, "utf8") : "",
      stderr: String(r.stderr || ""),
    };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

/** Skip the test out loud when there is no shell to run the script in. */
function needShell(t: { skip: (why: string) => void }): boolean {
  if (findShell()) return true;
  t.skip(
    "no POSIX shell on this machine (Git Bash, WSL or sh), so the shipped " +
      "entrypoint could not be run",
  );
  return false;
}

// ---- the shipped nginx config ---------------------------------------------

test("the nginx config SETS the key on the /api proxy", () => {
  const conf = readFileSync(TEMPLATE, "utf8");

  // The key comes from the placeholder the entrypoint fills in.
  assert.ok(
    conf.includes('proxy_set_header X-API-Key "@@AGENT_CORP_API_KEY@@";'),
    "the /api proxy must set X-API-Key from the placeholder",
  );

  // It is SET, not appended to what the browser sent: the browser's own
  // header is never read, so a stale key in a tab cannot break the
  // dashboard and the file's key always wins.
  assert.ok(
    !/\$http_x_api_key/i.test(conf),
    "the browser's X-API-Key must not be passed through",
  );

  // The header belongs to the /api proxy, not to the static files.
  const start = conf.indexOf("location /api/");
  const end = conf.indexOf("location /", start + 1);
  assert.ok(start > 0 && end > start, "the /api location must be there");
  assert.ok(
    conf.slice(start, end).includes('proxy_set_header X-API-Key "@@AGENT_CORP_API_KEY@@";'),
    "the key must be set inside the /api location",
  );
});

test("the nginx config keeps its own variables", () => {
  const conf = readFileSync(TEMPLATE, "utf8");
  // A blanket envsubst over this file would eat every one of these and
  // the dashboard would stop working.
  for (const v of [
    "$host",
    "$remote_addr",
    "$proxy_add_x_forwarded_for",
    "$scheme",
    "$http_upgrade",
    "$control_plane",
  ]) {
    assert.ok(conf.includes(v), `${v} must survive in the config`);
  }
  assert.ok(conf.includes("set $control_plane http://control-plane:8080;"));
  assert.ok(conf.includes("resolver 127.0.0.11"));
});

test("the Dockerfile renders the template before nginx starts", () => {
  const df = readFileSync(DOCKERFILE, "utf8");
  assert.ok(df.includes("COPY dashboard/nginx.conf /etc/nginx/nginx.conf.template"));
  assert.ok(df.includes("COPY dashboard/entrypoint.sh"));
  assert.ok(df.includes('ENTRYPOINT ["/usr/local/bin/agent-corp-entrypoint.sh"]'));
  assert.ok(df.includes('CMD ["nginx", "-g", "daemon off;"]'));
});

test("the dashboard is published on the loopback only, with the secrets file", () => {
  const compose = readFileSync(COMPOSE, "utf8");
  const start = compose.indexOf("  dashboard:");
  const end = compose.indexOf("  company-image:");
  assert.ok(start > 0 && end > start, "the dashboard service must be there");
  const service = compose.slice(start, end);
  assert.ok(
    service.includes('"127.0.0.1:8080:80"'),
    "the dashboard's port must be bound to the loopback",
  );
  assert.ok(
    service.includes("./config/secrets.env:/etc/agent-corp/secrets.env:ro"),
    "the dashboard must get the ONE secrets file, read-only",
  );
});

// ---- the rendering step ----------------------------------------------------

test("the key is read out of the secrets file", (t) => {
  if (!needShell(t)) return;
  const r = render(
    `# the ONE secrets file\nMINIMAX_API_KEY=sk-something-else\nAGENT_CORP_API_KEY=${KEY}\n`,
  );
  assert.equal(r.ok, true, r.stderr);
  assert.ok(r.config.includes(HEADER), r.config);
  assert.ok(!r.config.includes("@@AGENT_CORP_API_KEY@@"), "the placeholder must be gone");
});

test("a quoted value is unquoted", (t) => {
  if (!needShell(t)) return;
  const r = render(`AGENT_CORP_API_KEY="${KEY}"\n`);
  assert.equal(r.ok, true, r.stderr);
  assert.ok(r.config.includes(HEADER), r.config);
});

test("the key is read the way the control plane reads it", (t) => {
  if (!needShell(t)) return;
  // A commented-out line is not the key, and a similarly named
  // variable is not the key either.
  const r = render(
    `# AGENT_CORP_API_KEY=commented-out\n` +
      `X_AGENT_CORP_API_KEY=wrong-name\n` +
      `AGENT_CORP_API_KEY=${KEY}\n`,
  );
  assert.equal(r.ok, true, r.stderr);
  assert.ok(r.config.includes(HEADER), r.config);
  assert.ok(!r.config.includes("commented-out"));
  assert.ok(!r.config.includes("wrong-name"));
});

test("the first non-empty value wins, like the control plane's loader", (t) => {
  if (!needShell(t)) return;
  const r = render(`AGENT_CORP_API_KEY=\nAGENT_CORP_API_KEY=${KEY}\n`);
  assert.equal(r.ok, true, r.stderr);
  assert.ok(r.config.includes(HEADER), r.config);
});

test("a CRLF secrets file works", (t) => {
  if (!needShell(t)) return;
  const r = render(`AGENT_CORP_API_KEY=${KEY}\r\nSOMETHING_ELSE=1\r\n`);
  assert.equal(r.ok, true, r.stderr);
  assert.ok(r.config.includes(HEADER), r.config);
  // The CR must not ride along into the header.
  assert.ok(!r.config.includes("\r"), "the rendered config must not carry a CR");
});

test("a secrets file that is not there leaves the key empty and still renders", (t) => {
  if (!needShell(t)) return;
  const r = render(null);
  assert.equal(r.ok, true, r.stderr);
  assert.ok(
    r.config.includes('proxy_set_header X-API-Key "";'),
    "no key means an empty header, and the control plane's API is open",
  );
  // And the rest of the config is still a config.
  assert.ok(r.config.includes("location /api/"));
  assert.ok(r.config.includes("set $control_plane http://control-plane:8080;"));
  assert.ok(!r.config.includes("@@AGENT_CORP_API_KEY@@"));
});

test("the rendered config keeps nginx's own variables", (t) => {
  if (!needShell(t)) return;
  const r = render(`AGENT_CORP_API_KEY=${KEY}\n`);
  assert.equal(r.ok, true, r.stderr);
  for (const v of ["$host", "$remote_addr", "$http_upgrade", "$control_plane"]) {
    assert.ok(r.config.includes(v), `${v} must survive the render`);
  }
});

test("the key is never printed", (t) => {
  if (!needShell(t)) return;
  const r = render(`AGENT_CORP_API_KEY=${KEY}\n`);
  assert.equal(r.ok, true, r.stderr);
  assert.ok(!r.stderr.includes(KEY), "the key must never be logged");
  assert.ok(r.stderr.includes("secrets.env"), "the entrypoint says where the key came from");
});
