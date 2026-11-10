/**
 * THE BRIEF ACCEPTS FILES, AND THE CREW READS THEM.
 *
 * v2.2.178. The customer asked for it in their own words:
 *
 *   "also need a way for the brief to accept files so it can then work
 *    on them by reading the contents and figure out what to do"
 *
 * These tests protect the rules that make that true:
 *
 *   * the CONTENTS of an attached file travel in the brief, so the
 *     crew can read them and work out what the job needs;
 *   * the customer's own words come FIRST, because the kernel reads
 *     the FIRST deliverable contract it finds, and a file that happens
 *     to mention one must not override the brief that came with it;
 *   * a file that is not text says so, plainly, rather than pretending
 *     to be carried;
 *   * a file the product could not take is NEVER a reason to refuse
 *     the job -- the customer's words are a complete job on their own
 *     -- but it is still named in the brief, so the crew is told it
 *     did not arrive, and the job page says so in the open;
 *   * a file bigger than the budget is cut and says it was cut -- a
 *     brief that silently loses the tail of a file is a brief that
 *     lies;
 *   * a file's NAME is never in backticks, because the kernel reads a
 *     backticked name as a file the deliverable must contain, and an
 *     attached file is not a deliverable.
 *
 * The TSX is bundled with esbuild (vite's own bundler, already
 * installed) so it can be loaded from Node.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import React from "react";
import ReactDOMServer from "react-dom/server";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

const { renderToStaticMarkup } = ReactDOMServer;

async function loadModule(entry: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, "module.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", ...entry.split("/"))],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: {
        js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);",
      },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

async function loadAttachments(): Promise<any> {
  return loadModule("components/BriefAttachments.tsx", "attachments");
}

/** A file the customer attached, as the dashboard holds it. */
function file(name: string, text: string, over: Record<string, any> = {}): any {
  return {
    name,
    size: text.length,
    kind: "text/plain",
    text,
    readable: true,
    total: text.length,
    truncated: false,
    ...over,
  };
}

test("an attached file's CONTENTS travel in the brief", async () => {
  const att = await loadAttachments();
  const section = att.attachmentsSection([
    file("notes.md", "The customer wants a landing page for a coffee brand."),
  ]);
  assert.ok(section.includes("The customer wants a landing page for a coffee brand."),
    "the crew must be able to READ the file, not just see its name");
  assert.ok(section.includes("notes.md"), "the file is named");
  assert.ok(section.includes(att.ATTACHMENTS_MARKER), "the section is marked");
});

test("the customer's own words come first, so their brief keeps the contract", async () => {
  const att = await loadAttachments();
  const brief =
    "Write the landing page.\n\nRequired sections (use these exact markdown headers):\n## Hero\n## Problem\n\n" +
    att.attachmentsSection([file("notes.md", "Some notes about the brand.")]);
  const at = brief.indexOf(att.ATTACHMENTS_MARKER);
  const contract = brief.indexOf("Required sections");
  assert.ok(contract >= 0 && at > contract,
    "the brief's own declaration must come before the attachment, because " +
    "the kernel reads the FIRST declaration it finds");
});

test("a file's NAME is never in backticks", async () => {
  const att = await loadAttachments();
  const section = att.attachmentsSection([file("notes.md", "hello")]);
  assert.ok(!section.includes("`"),
    "a backticked name is read by the kernel as a file the deliverable " +
    "must contain, and an attached file is not a deliverable");
});

test("a file that is not text says so, plainly", async () => {
  const att = await loadAttachments();
  const section = att.attachmentsSection([
    file("report.pdf", "", { readable: false, kind: "application/pdf", size: 812340 }),
  ]);
  assert.ok(section.includes("report.pdf"), "the file is still named");
  assert.ok(section.includes("did not reach the product"),
    "the crew must be told the contents are missing, not left to guess");
  assert.ok(section.includes("could not be carried"),
    "and told why: it is not text, so the contents could not travel");
  assert.ok(section.includes("not text"),
    "and told WHY: the file is not something that can be read as text");
  assert.ok(section.includes("application/pdf"),
    "the file's type is named, so the crew knows what the customer meant");
});

test("a file bigger than the budget is cut, and says it was cut", async () => {
  const att = await loadAttachments();
  const big = "x".repeat(att.MAX_ATTACHMENT_CHARS + 500);
  const clipped = att.clipText(big, att.MAX_ATTACHMENT_CHARS);
  assert.ok(clipped.truncated, "the cut must be visible");
  assert.ok(clipped.text.includes("was not carried into the brief"),
    "the customer must be able to see that the file did not arrive whole");
  assert.ok(clipped.text.length < big.length, "the tail is really gone");
});

test("the budget is the kernel's own number", async () => {
  const att = await loadAttachments();
  assert.equal(att.MAX_TOTAL_ATTACHMENT_CHARS, 40000);
  assert.equal(att.MAX_ATTACHMENT_CHARS, 24000);
});

test("a brief with no files carries no section", async () => {
  const att = await loadAttachments();
  assert.equal(att.attachmentsSection([]), "",
    "every brief would look like it had attachments");
});

test("the job page shows the customer's brief and the files as two things", async () => {
  const att = await loadAttachments();
  const brief =
    "Write the landing page.\n\n" +
    att.attachmentsSection([file("notes.md", "Some notes about the brand.")]);
  const split = att.splitBrief(brief);
  assert.equal(split.brief, "Write the landing page.");
  assert.ok(split.section.includes("Some notes about the brand."),
    "the files are still on the page -- just not in the customer's brief");
});

test("the create form sends the brief WITH the attachments", async () => {
  const att = await loadAttachments();
  const view = await loadModule("views/ThreadsView.tsx", "attachview");
  const body = view.newThreadBody({
    title: "A job",
    brief: "Write the landing page.",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: "0.90",
    attachments: [file("notes.md", "The brand is called Tico Coffee.")],
  });
  assert.ok(body.brief.includes("Write the landing page."));
  assert.ok(body.brief.includes("The brand is called Tico Coffee."),
    "the contents must travel with the job, or the crew cannot read them");
});

test("the Home page's submit box sends the brief WITH the attachments", async () => {
  const att = await loadAttachments();
  const home = await loadModule("views/HomeView.tsx", "attachhome");
  const body = home.homeJobBody({
    title: "A job",
    brief: "Write the landing page.",
    assignedTo: "",
    thinking: "auto",
    qualityBar: "0.90",
    attachments: [file("notes.md", "The brand is called Tico Coffee.")],
  });
  assert.ok(body.brief.includes("The brand is called Tico Coffee."));
  assert.equal(body.quality_bar, 0.9, "the bar still travels with the job");
});

test("a job with a title and no brief still falls back to the title", async () => {
  const att = await loadAttachments();
  const view = await loadModule("views/ThreadsView.tsx", "attachview2");
  const body = view.newThreadBody({
    title: "A job",
    brief: "",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: "0.90",
  });
  assert.equal(body.brief, "A job",
    "a job with a title and no brief falls back to the title, as it always did");
});

test("a file the product could not take does NOT stop the job", async () => {
  const att = await loadAttachments();
  // A picture: its contents cannot travel in the brief, so if the
  // product does not take it, NOTHING of it reaches the crew.
  const picture = file("poster.png", "", { readable: false, kind: "image/png" });
  const prepared = await att.prepareAttachments([picture], async () => {
    throw new Error("404 Not Found");
  });
  assert.deepEqual(prepared.missing, ["poster.png"],
    "the file is still reported as one that reached nobody");
  assert.equal(prepared.failed.length, 1);
  assert.ok(prepared.failed[0].reason.includes("404"),
    "the reason is kept, so the customer can be told what happened");
  assert.equal(prepared.attachments.length, 1,
    "the file is STILL named in the brief: a file that is lost must not " +
    "be lost twice, or the crew is never told and the job quietly " +
    "ignores the picture the customer attached");
  const section = att.attachmentsSection(prepared.attachments);
  assert.ok(section.includes("poster.png"),
    "the crew is told WHICH file did not arrive");
  assert.ok(section.includes("did not reach the product"));
});

test("the job page opens the attached files itself when one did not arrive", async () => {
  const att = await loadAttachments();
  const lost = att.attachmentsSection([
    file("poster.png", "", { readable: false, kind: "image/png" }),
  ]);
  assert.equal(att.sectionHasMissingFile(lost), true,
    "the customer must not have to click to find a file that was lost");
  const arrived = att.attachmentsSection([
    file("notes.md", "hello", { uploadedId: "a1b2c3" }),
  ]);
  assert.equal(att.sectionHasMissingFile(arrived), false,
    "a job whose files all arrived must not be shouted at");
});

test("the job page says WHICH loss it was, because the customer can act on it", async () => {
  const att = await loadAttachments();
  // A file that reached NOBODY: the job may need what is inside it.
  const nothing = att.fileNotice(
    att.attachmentsSection([
      file("poster.png", "", { readable: false, kind: "image/png" }),
    ]),
  );
  assert.ok(nothing.includes("did not reach the crew at all"),
    "the customer has to know nothing of it arrived");
  assert.ok(nothing.includes("say so"),
    "and has to be told what they can do about it");
  // A file whose CONTENTS travelled, but not the file itself.
  const carried = att.fileNotice(
    att.attachmentsSection([file("notes.md", "The brand is Tico Coffee.")]),
  );
  assert.ok(carried.includes("reached the crew as text"),
    "the crew has the contents, and the customer is told that");
  assert.ok(!carried.includes("did not reach the crew at all"),
    "the two losses are not the same and must not be said the same");
  // Everything arrived: nothing to say.
  assert.equal(
    att.fileNotice(
      att.attachmentsSection([file("notes.md", "hello", { uploadedId: "a1b2c3" })]),
    ),
    "",
    "a job with no loss must not carry a warning",
  );
});

test("a text file that could not be uploaded still travels in the brief", async () => {
  const att = await loadAttachments();
  const notes = file("notes.md", "The brand is called Tico Coffee.");
  const prepared = await att.prepareAttachments([notes], async () => {
    throw new Error("404 Not Found");
  });
  assert.deepEqual(prepared.missing, [],
    "the contents are in the brief, so the crew can still work");
  assert.equal(prepared.attachments.length, 1);
  const section = att.attachmentsSection(prepared.attachments);
  assert.ok(section.includes("The brand is called Tico Coffee."),
    "the contents must still travel");
  assert.ok(section.includes("did not reach the product"),
    "and the brief must say the file itself did not arrive");
});

test("a file the product took is named in the brief, so the crew reads it", async () => {
  const att = await loadAttachments();
  const prepared = await att.prepareAttachments(
    [file("notes.md", "hello")],
    async () => ({ id: "a1b2c3", name: "notes.md" }),
  );
  const section = att.attachmentsSection(prepared.attachments);
  assert.ok(section.includes("read it with read_file"),
    "the crew is told the file is there and how to read it");
  assert.ok(section.includes("notes.md"));
});

test("the client uploads the file's BYTES, with its name", async () => {
  const mod = await loadModule("lib/api.ts", "apiclient");
  const seen: any[] = [];
  const realFetch = globalThis.fetch;
  (globalThis as any).fetch = async (u: any, init: any) => {
    seen.push({ url: String(u), init });
    return {
      ok: true,
      status: 201,
      statusText: "Created",
      json: async () => ({ id: "a1b2c3", name: "poster.png", size: 3 }),
      text: async () => "",
    } as any;
  };
  try {
    await mod.api.uploadAttachment({
      filename: "poster.png",
      contentType: "image/png",
      bytes: new Uint8Array([1, 2, 3]),
    });
  } finally {
    (globalThis as any).fetch = realFetch;
  }
  assert.equal(seen.length, 1);
  assert.match(seen[0].url, /\/api\/v2\/attachments$/);
  assert.equal(seen[0].init.method, "POST");
  assert.equal(seen[0].init.headers["Content-Type"], "image/png");
  assert.equal(
    decodeURIComponent(seen[0].init.headers["X-Filename"]),
    "poster.png",
    "the server has to be told which file this is",
  );
  assert.deepEqual(
    Array.from(new Uint8Array(seen[0].init.body)),
    [1, 2, 3],
    "the bytes must go up raw: a picture cannot travel as text",
  );
});

test("the picker shows what is attached, and says when a file is not text", async () => {
  const att = await loadAttachments();
  const markup = renderToStaticMarkup(
    React.createElement(att.BriefAttachments, {
      attachments: [
        file("notes.md", "hello"),
        file("report.pdf", "", { readable: false, kind: "application/pdf" }),
      ],
      onChange: () => {},
    }),
  );
  assert.ok(markup.includes("notes.md"));
  assert.ok(markup.includes("report.pdf"));
  assert.ok(markup.includes("not text"),
    "a file the crew cannot read must be said so before the job is opened");
  assert.ok(markup.includes('type="file"'), "the customer picks the files");
});

test("the job page says in the open when a file did not reach the crew", async () => {
  const att = await loadAttachments();
  const view = await loadModule("views/ThreadsView.tsx", "threaddetail");
  const brief =
    "Write the landing page.\n\n" +
    att.attachmentsSection([
      file("poster.png", "", { readable: false, kind: "image/png" }),
    ]);
  const markup = renderToStaticMarkup(
    React.createElement(view.ThreadDetail, {
      thread: {
        id: "t1",
        title: "A job",
        brief,
        state: "open",
        assigned_bots: [],
        created_at: 0,
        updated_at: 0,
      },
      bots: [],
      live: null,
      showAdvanced: false,
      setShowAdvanced: () => {},
      refresh: async () => {},
    } as any),
  );
  assert.ok(markup.includes("did not reach the crew at all"),
    "the customer has to be told, on the page they are looking at, that a " +
    "file of theirs reached nobody");
  assert.ok(
    /<details[^>]*open/.test(markup),
    "the attached-files panel opens by itself: a customer must not have to " +
    "click to find a file that was lost",
  );
  assert.ok(markup.includes("Write the landing page."),
    "and the customer's own words are still the brief");
});

test("the picker removes a file when the customer removes it", async () => {
  const att = await loadAttachments();
  const markup = renderToStaticMarkup(
    React.createElement(att.BriefAttachments, {
      attachments: [file("notes.md", "hello")],
      onChange: () => {},
    }),
  );
  assert.ok(markup.includes("Remove notes.md"),
    "a file that was attached by mistake must be removable");
});
