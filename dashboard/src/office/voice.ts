/**
 * THE OPERATOR'S VOICE, AS BYTES A PROVIDER ACCEPTS.
 *
 * The office records with `MediaRecorder`, and a browser's default
 * recording is a `webm` container. The speech-to-text provider does NOT
 * take webm: its accepted formats are wav / aiff / flac / alac / mp3 /
 * aac / opus / ogg, and it says outright that recognition "does not
 * benefit from high sample rates or stereo" and recommends mono 16 kHz.
 *
 * So the recording is decoded in the browser and re-encoded here as a
 * mono 16 kHz 16-bit WAV. That is a format the provider names, at the
 * rate it recommends, and at 32 kB a second it stays far under the
 * 50 MB / 500 s limits.
 *
 * Everything in this file is PURE: no `AudioContext`, no `MediaRecorder`,
 * no DOM. The browser parts live in `AgentChat.tsx`, which calls these.
 */

/** The rate the provider recommends for speech recognition. */
export const TARGET_SAMPLE_RATE = 16000

/**
 * The recording types to ask `MediaRecorder` for, best first. The
 * container hardly matters -- the audio is re-encoded to WAV before it
 * is sent -- so this is only about picking something the browser will
 * actually record.
 */
export const RECORDING_MIME_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4",
] as const

/**
 * The first type the browser supports, or "" when it supports none.
 * `isSupported` is injected so this is testable without a browser.
 */
export function pickMimeType(
  candidates: readonly string[],
  isSupported: (type: string) => boolean,
): string {
  for (const type of candidates) {
    if (typeof type === "string" && type && isSupported(type)) return type
  }
  return ""
}

/**
 * Several channels folded into one, by averaging.
 *
 * A stereo recording is two arrays of the same length; a mono one is a
 * single array. Anything else (an empty list, mismatched lengths) folds
 * to what can be read rather than throwing: a voice message that fails
 * to downmix is worse than one that loses a channel.
 */
export function downmix(channels: Float32Array[]): Float32Array {
  const usable = channels.filter((c) => c && c.length > 0)
  if (usable.length === 0) return new Float32Array(0)
  if (usable.length === 1) return usable[0].slice()
  const length = Math.min(...usable.map((c) => c.length))
  const out = new Float32Array(length)
  for (let i = 0; i < length; i++) {
    let sum = 0
    for (const channel of usable) sum += channel[i]
    out[i] = sum / usable.length
  }
  return out
}

/**
 * Resample by averaging each output window.
 *
 * A box filter rather than an interpolator: it is the crude low-pass
 * that keeps a 48 kHz signal from aliasing into the 16 kHz one, and it
 * handles any ratio rather than only the ones that divide evenly.
 */
export function resample(input: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (!input || input.length === 0) return new Float32Array(0)
  if (!Number.isFinite(fromRate) || !Number.isFinite(toRate) || fromRate <= 0 || toRate <= 0) {
    return input.slice()
  }
  if (fromRate === toRate) return input.slice()
  const ratio = fromRate / toRate
  const outLength = Math.max(1, Math.floor(input.length / ratio))
  const out = new Float32Array(outLength)
  for (let i = 0; i < outLength; i++) {
    const start = Math.floor(i * ratio)
    const end = Math.min(input.length, Math.floor((i + 1) * ratio))
    let sum = 0
    let count = 0
    for (let j = start; j < end; j++) {
      sum += input[j]
      count++
    }
    out[i] = count > 0 ? sum / count : 0
  }
  return out
}

/**
 * A mono 16-bit PCM WAV, from samples in [-1, 1].
 *
 * The header is the canonical 44-byte RIFF/WAVE one, written by hand:
 * a browser has no WAV encoder, and pulling in a dependency to write 44
 * bytes would be absurd. Samples are clamped before they are scaled, so
 * a decoded value outside [-1, 1] wraps to the loudest sample rather
 * than to a different pitch.
 */
export function encodeWav(samples: Float32Array, sampleRate: number): Uint8Array {
  const rate = Number.isFinite(sampleRate) && sampleRate > 0 ? Math.floor(sampleRate) : TARGET_SAMPLE_RATE
  const data = samples ? samples.length : 0
  const bytes = new Uint8Array(44 + data * 2)
  const view = new DataView(bytes.buffer)

  const ascii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) bytes[offset + i] = text.charCodeAt(i)
  }

  ascii(0, "RIFF")
  view.setUint32(4, 36 + data * 2, true)
  ascii(8, "WAVE")
  ascii(12, "fmt ")
  view.setUint32(16, 16, true) // PCM chunk size
  view.setUint16(20, 1, true) // format: PCM
  view.setUint16(22, 1, true) // channels: mono
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true) // byte rate: rate * channels * bytes
  view.setUint16(32, 2, true) // block align
  view.setUint16(34, 16, true) // bits per sample
  ascii(36, "data")
  view.setUint32(40, data * 2, true)

  let offset = 44
  for (let i = 0; i < data; i++) {
    const raw = samples[i]
    const clamped = Number.isFinite(raw) ? Math.max(-1, Math.min(1, raw)) : 0
    view.setInt16(offset, Math.round(clamped * 32767), true)
    offset += 2
  }
  return bytes
}

/**
 * The whole recording, as the bytes the provider is asked to read:
 * downmixed, resampled to 16 kHz, and encoded as WAV.
 */
export function toSpeechWav(channels: Float32Array[], fromRate: number): Uint8Array {
  return encodeWav(resample(downmix(channels), fromRate, TARGET_SAMPLE_RATE), TARGET_SAMPLE_RATE)
}
