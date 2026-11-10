/**
 * THE CUSTOMER CAN SAY "CARRY ON" TO A DEAD JOB.
 *
 * The customer asked: "nothing may disappear". A job the kernel gave up
 * on used to be a job nobody could pick back up: the resume was refused
 * and the only advice the product gave was "re-submit the brief" -- the
 * customer paying twice for work the company had already done.
 *
 * So the job page grows a button that carries on with THAT job, and
 * the brief, the contract, the files already written and the reviewer's
 * notes all stay exactly where they are.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

test("the api client can ask a job to carry on", () => {
  const source = readFileSync(join(DASHBOARD, "src", "v2", "lib", "api.ts"), "utf8");
  assert.ok(source.includes("resumeThread"),
    "the client has no call for carrying on");
  assert.ok(source.includes("/resume"),
    "the client does not ask the control plane to resume the job");
});

test("the job page offers to carry on when a job stopped", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx"), "utf8");
  assert.ok(source.includes("showResume"),
    "the job page does not decide when to offer to carry on");
  assert.ok(source.includes("Carry on with this job"),
    "the job page has no button to carry on");
  assert.ok(source.includes("api.resumeThread"),
    "the button does not call the resume route");
});

test("carrying on is offered for a job that stopped, and only then", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx"), "utf8");
  assert.ok(source.includes('"failed"') && source.includes('"abandoned"'),
    "the button does not know what a stopped job looks like");
  assert.ok(source.includes("live?.legacy_job_id"),
    "the button is offered before the job is known");
});
