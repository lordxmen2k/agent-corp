/**
 * THE OPERATOR'S VOICE, AS BYTES THE PROVIDER ACCEPTS.
 *
 * A browser records `webm`; the speech-to-text provider takes wav /
 * aiff / flac / alac / mp3 / aac / opus / ogg and says outright that
 * recognition "does not benefit from high sample rates or stereo" and
 * recommends mono 16 kHz. These tests pin the conversion that bridges
 * the two, and the fact that the result fits the provider's limits.
 *
 * `voice.ts` is pure, so it is loaded and exercised here without a
 * browser. Every test reaches it through `voice()`, so on a tree
 * without the module they fail on an assertion rather than on a load
 * error.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "office", src)],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

let V: any = null;
try {
  V = await load("voice.ts", "voice");
} catch {
  V = null;
}

function voice(): any {
  assert.ok(V, "src/office/voice.ts does not exist: a voice message cannot be turned into audio the provider accepts");
  return V;
}

/** A signal of `n` samples, all the same value. */
function flat(n: number, value = 0.5): Float32Array {
  const out = new Float32Array(n);
  out.fill(value);
  return out;
}

function ascii(bytes: Uint8Array, offset: number, length: number): string {
  return String.fromCharCode(...bytes.slice(offset, offset + length));
}

// ---- the recording type --------------------------------------------------

test("the first recording type the browser supports is the one used", () => {
  const { pickMimeType, RECORDING_MIME_TYPES } = voice();
  const picked = pickMimeType(RECORDING_MIME_TYPES, (t) => t === "audio/ogg;codecs=opus");
  assert.equal(picked, "audio/ogg;codecs=opus");
});

test("a browser that supports none yields no type rather than a lie", () => {
  const { pickMimeType } = voice();
  assert.equal(pickMimeType(["audio/webm", "audio/mp4"], () => false), "");
});

test("an empty candidate is never picked", () => {
  const { pickMimeType } = voice();
  assert.equal(pickMimeType(["", "audio/webm"], (t) => t === "" || t === "audio/webm"), "audio/webm");
});

// ---- downmix -------------------------------------------------------------

test("a mono recording is copied, not aliased", () => {
  const { downmix } = voice();
  const one = flat(10, 0.25);
  const out = downmix([one]);
  assert.deepEqual(Array.from(out), Array.from(one));
  assert.notEqual(out, one, "the caller's buffer was handed back");
});

test("stereo is folded by averaging", () => {
  const { downmix } = voice();
  const left = new Float32Array([1, 0, -1, 0]);
  const right = new Float32Array([0, 1, 0, -1]);
  assert.deepEqual(Array.from(downmix([left, right])), [0.5, 0.5, -0.5, -0.5]);
});

test("channels of different lengths fold to what can be read", () => {
  const { downmix } = voice();
  const out = downmix([new Float32Array([1, 1, 1, 1]), new Float32Array([0, 0])]);
  assert.equal(out.length, 2);
  assert.deepEqual(Array.from(out), [0.5, 0.5]);
});

test("no channels is an empty recording, not a throw", () => {
  const { downmix } = voice();
  assert.equal(downmix([]).length, 0);
  assert.equal(downmix([new Float32Array(0)]).length, 0);
});

// ---- resample ------------------------------------------------------------

test("48 kHz becomes 16 kHz at a third of the length", () => {
  const { resample } = voice();
  const out = resample(flat(48000), 48000, 16000);
  assert.equal(out.length, 16000);
});

test("a constant signal stays constant through the resample", () => {
  const { resample } = voice();
  const out = resample(flat(900, 0.5), 48000, 16000);
  for (const sample of out) assert.ok(Math.abs(sample - 0.5) < 1e-6, `sample drifted to ${sample}`);
});

test("the same rate is a copy, not a resample", () => {
  const { resample } = voice();
  const input = flat(100, 0.1);
  const out = resample(input, 16000, 16000);
  assert.deepEqual(Array.from(out), Array.from(input));
  assert.notEqual(out, input);
});

test("a nonsense rate is left alone rather than dividing by zero", () => {
  const { resample } = voice();
  const input = flat(10, 0.2);
  assert.equal(resample(input, 0, 16000).length, 10);
  assert.equal(resample(input, 48000, Number.NaN).length, 10);
  assert.equal(resample(new Float32Array(0), 48000, 16000).length, 0);
});

// ---- the WAV -------------------------------------------------------------

test("the header is a canonical mono 16-bit PCM RIFF/WAVE", () => {
  const { encodeWav } = voice();
  const bytes = encodeWav(flat(100), 16000);
  const view = new DataView(bytes.buffer);

  assert.equal(ascii(bytes, 0, 4), "RIFF");
  assert.equal(ascii(bytes, 8, 4), "WAVE");
  assert.equal(ascii(bytes, 12, 4), "fmt ");
  assert.equal(ascii(bytes, 36, 4), "data");
  assert.equal(view.getUint32(16, true), 16, "the fmt chunk is not 16 bytes");
  assert.equal(view.getUint16(20, true), 1, "the format is not PCM");
  assert.equal(view.getUint16(22, true), 1, "the file is not mono");
  assert.equal(view.getUint32(24, true), 16000, "the sample rate is wrong");
  assert.equal(view.getUint16(34, true), 16, "the samples are not 16-bit");
  assert.equal(view.getUint32(40, true), 200, "the data chunk length is wrong");
  assert.equal(bytes.length, 44 + 200);
});

test("a sample outside [-1, 1] clamps instead of wrapping", () => {
  const { encodeWav } = voice();
  const bytes = encodeWav(new Float32Array([2, -2, Number.NaN, 0]), 16000);
  const view = new DataView(bytes.buffer);
  assert.equal(view.getInt16(44, true), 32767);
  assert.equal(view.getInt16(46, true), -32767);
  assert.equal(view.getInt16(48, true), 0, "a NaN sample became noise");
  assert.equal(view.getInt16(50, true), 0);
});

test("a nonsense sample rate falls back to the rate the provider recommends", () => {
  const { encodeWav, TARGET_SAMPLE_RATE } = voice();
  const view = new DataView(encodeWav(flat(4), 0).buffer);
  assert.equal(view.getUint32(24, true), TARGET_SAMPLE_RATE);
});

// ---- the whole recording -------------------------------------------------

test("a stereo 48 kHz recording becomes a mono 16 kHz WAV", () => {
  const { toSpeechWav, TARGET_SAMPLE_RATE } = voice();
  const bytes = toSpeechWav([flat(48000, 0.4), flat(48000, 0.6)], 48000);
  const view = new DataView(bytes.buffer);

  assert.equal(ascii(bytes, 0, 4), "RIFF");
  assert.equal(view.getUint16(22, true), 1, "the file is not mono");
  assert.equal(view.getUint32(24, true), TARGET_SAMPLE_RATE);
  assert.equal(view.getUint32(40, true), 16000 * 2, "the data length is not one third of the input");
  assert.equal(bytes.length, 44 + 16000 * 2);
});

test("five hundred seconds of speech fits the provider's 50 MB limit", () => {
  const { TARGET_SAMPLE_RATE } = voice();
  const bytesPerSecond = TARGET_SAMPLE_RATE * 2; // mono, 16-bit
  const fiveHundredSeconds = bytesPerSecond * 500;
  assert.ok(
    fiveHundredSeconds < 50 * 1024 * 1024,
    `500 s is ${fiveHundredSeconds} bytes, which the provider refuses`,
  );
});
