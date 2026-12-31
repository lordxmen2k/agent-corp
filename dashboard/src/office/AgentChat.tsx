import { useRef, useState, useSyncExternalStore } from 'react'
import { applyReply, applyTranscript, type ChatReply, type ChatTurn, type Transcript } from './chat'
import { defaultChatStore, type ChatStore } from './chatStore'
import { RECORDING_MIME_TYPES, pickMimeType, toSpeechWav } from './voice'

/**
 * TALKING TO ONE AGENT, BY TEXT OR BY VOICE.
 *
 * The operator asked for it in their own words (2026-12-30):
 *
 *   "once one shows up I can type a message or send him a voice message
 *    (which is converted to text) for them to understand what I am
 *    trying to accomplish or bounce ideas for a project."
 *
 * This panel is the input half of that. It knows nothing about the
 * office: it is handed a Bot id and a name, and it sends turns to
 * `POST /api/v2/bots/{id}/chat`. Which crew stands in the room is the
 * office's business, not this panel's.
 *
 * NOTHING HERE RUNS AT RENDER TIME. Recording, decoding and fetching
 * all happen in handlers, so the panel renders under
 * `renderToStaticMarkup` and is testable without a browser. The rules
 * that decide what a turn does to the conversation live in `chat.ts`,
 * which is pure and has its own tests.
 */

export interface AgentChatProps {
  botId: string
  name: string
  tagline?: string
  /** Injected so a test can drive the panel without a network. */
  send?: (botId: string, body: { message: string; history: ChatTurn[] }) => Promise<ChatReply>
  /** Injected for the same reason. */
  transcribe?: (body: { filename: string; contentType: string; bytes: Uint8Array }) => Promise<Transcript>
  /** Where this agent's transcript lives. Defaults to the office's own store. */
  chatStore?: ChatStore
}

async function defaultSend(botId: string, body: { message: string; history: ChatTurn[] }): Promise<ChatReply> {
  const { api } = await import('../v2/lib/api')
  return api.botChat(botId, body)
}

async function defaultTranscribe(body: { filename: string; contentType: string; bytes: Uint8Array }): Promise<Transcript> {
  const { api } = await import('../v2/lib/api')
  return api.transcribeVoice(body)
}

/** A refusal, as one sentence. Never a stack, never "something went wrong". */
function sentenceOf(err: unknown): string {
  if (err instanceof Error && err.message.trim()) return err.message
  if (typeof err === 'string' && err.trim()) return err
  return 'the request did not come back'
}

export function AgentChat({ botId, name, tagline, send, transcribe, chatStore }: AgentChatProps) {
  const store = chatStore ?? defaultChatStore
  // The transcript belongs to the AGENT, not to the panel: walking to
  // the next desk and back finds the conversation as it was left.
  // `getServerSnapshot` is the same reader, so the panel still renders
  // under renderToStaticMarkup.
  const turns = useSyncExternalStore(
    store.subscribe,
    () => store.get(botId),
    () => store.get(botId),
  )
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [recording, setRecording] = useState(false)
  const [shownBot, setShownBot] = useState(botId)

  // Walking to another agent clears the draft and the message that was
  // meant for the one just left. Derived DURING RENDER, not in an
  // effect, so the previous agent's words are never drawn under this
  // agent's name for a frame.
  if (shownBot !== botId) {
    setShownBot(botId)
    setInput('')
    setError('')
  }

  const recorderRef = useRef<{ stop: () => void } | null>(null)
  const sendFn = send ?? defaultSend
  const transcribeFn = transcribe ?? defaultTranscribe

  async function onSend() {
    const text = input.trim()
    if (!text || busy || recording) return
    setBusy(true)
    setError('')
    setInput('')
    try {
      const out = await sendFn(botId, { message: text, history: turns })
      const done = applyReply(turns, text, out)
      store.set(botId, done.turns)
      setInput(done.input)
      setError(done.error)
    } catch (err) {
      // The request never reached the agent: the words come back and
      // the reason is shown, exactly as a refusal is.
      setInput(text)
      setError(sentenceOf(err))
    } finally {
      setBusy(false)
    }
  }

  async function onMic() {
    if (busy) return
    if (recording) {
      recorderRef.current?.stop()
      return
    }
    setError('')
    const media = typeof navigator !== 'undefined' ? navigator.mediaDevices : undefined
    if (!media?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('this browser cannot record audio, so type the message instead')
      return
    }
    let stream: MediaStream
    try {
      stream = await media.getUserMedia({ audio: true })
    } catch {
      setError('the microphone was not allowed, so type the message instead')
      return
    }
    const type = pickMimeType(RECORDING_MIME_TYPES, (t) => MediaRecorder.isTypeSupported(t))
    const recorder = type ? new MediaRecorder(stream, { mimeType: type }) : new MediaRecorder(stream)
    const chunks: BlobPart[] = []
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) chunks.push(event.data)
    }
    recorder.onstop = () => {
      stream.getTracks().forEach((track) => track.stop())
      setRecording(false)
      recorderRef.current = null
      void finishRecording(new Blob(chunks, { type: recorder.mimeType || type || 'audio/webm' }))
    }
    recorder.start()
    recorderRef.current = recorder
    setRecording(true)
  }

  async function finishRecording(blob: Blob) {
    setBusy(true)
    setError('')
    try {
      const bytes = await decodeToWav(blob)
      const out = await transcribeFn({ filename: 'voice.wav', contentType: 'audio/wav', bytes })
      const done = applyTranscript(out)
      setInput(done.input)
      setError(done.error)
    } catch (err) {
      setError(sentenceOf(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-3" data-testid="agent-chat">
      <div>
        <div className="text-sm font-semibold text-text" data-testid="agent-chat-name">{name}</div>
        {tagline ? <div className="text-xs text-text-muted">{tagline}</div> : null}
      </div>

      <div className="space-y-2 max-h-64 overflow-y-auto" data-testid="agent-chat-turns">
        {turns.length === 0 ? (
          <div className="text-xs text-text-dim">Say something to {name}.</div>
        ) : (
          turns.map((turn, i) => (
            <div key={i} className={turn.role === 'user' ? 'text-xs text-text' : 'text-xs text-text-muted'}>
              <span className="font-mono text-text-dim">{turn.role === 'user' ? 'you' : name.toLowerCase()}: </span>
              {turn.content}
            </div>
          ))
        )}
      </div>

      {error ? (
        <div className="text-xs text-amber-400" data-testid="agent-chat-error">{error}</div>
      ) : null}

      <div className="flex gap-2">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void onSend()
            }
          }}
          rows={2}
          placeholder={`Message ${name}…`}
          aria-label={`Message ${name}`}
          className="flex-1 px-2 py-1 text-xs bg-transparent border border-[var(--border)] rounded text-text"
          data-testid="agent-chat-input"
        />
        <button
          type="button"
          onClick={() => void onSend()}
          disabled={busy || recording || input.trim().length === 0}
          className="px-3 py-1 border border-[var(--border)] rounded text-xs text-text disabled:opacity-40"
          data-testid="agent-chat-send"
        >
          {busy ? '…' : 'Send'}
        </button>
        <button
          type="button"
          onClick={() => void onMic()}
          disabled={busy}
          aria-label={recording ? 'Stop recording' : 'Record a voice message'}
          className="px-3 py-1 border border-[var(--border)] rounded text-xs text-text disabled:opacity-40"
          data-testid="agent-chat-mic"
        >
          {recording ? 'Stop' : '🎤'}
        </button>
      </div>
    </div>
  )
}

/**
 * The recording, as a mono 16 kHz WAV.
 *
 * The browser's own decoder does the hard part (`decodeAudioData`
 * understands whatever `MediaRecorder` produced); the conversion to a
 * format the provider names is `voice.ts`, which is pure and tested.
 */
async function decodeToWav(blob: Blob): Promise<Uint8Array> {
  const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
  if (!Ctx) throw new Error('this browser cannot decode audio, so type the message instead')
  const context = new Ctx()
  try {
    const buffer = await context.decodeAudioData(await blob.arrayBuffer())
    const channels: Float32Array[] = []
    for (let c = 0; c < buffer.numberOfChannels; c++) channels.push(buffer.getChannelData(c))
    return toSpeechWav(channels, buffer.sampleRate)
  } finally {
    void context.close()
  }
}
