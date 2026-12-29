/**
 * NOTHING LINKS TO A PATH THAT ONLY REDIRECTS.
 *
 * The redirects exist for bookmarks and old links. A view that still
 * points at one makes the operator travel through a redirect on every
 * click.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = resolve(HERE, "..", "src");

function tsxFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) out.push(...tsxFiles(path));
    else if (name.endsWith(".tsx")) out.push(path);
  }
  return out;
}

const FORBIDDEN = [
  'to="/v2',
  "to={`/v2",
  'href="/v2',
  "href={`/v2",
  'nav("/v2',
  "nav(`/v2",
  'navigate("/v2',
  "navigate(`/v2",
];

test("no view links to a legacy path", () => {
  const offenders: string[] = [];
  for (const file of tsxFiles(SRC)) {
    const text = readFileSync(file, "utf8");
    for (const needle of FORBIDDEN) {
      if (text.includes(needle)) offenders.push(`${file}: ${needle}`);
    }
  }
  assert.deepEqual(offenders, [],
    "these views still point at a path that only redirects");
});
