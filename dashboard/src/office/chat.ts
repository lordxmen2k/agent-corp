/**
 * WHAT A TURN DOES TO THE CONVERSATION.
 *
 * The rules are small and they are the whole reason this module exists:
 * they are the part of the chat panel that must be right, and they are
 * pure, so they are tested instead of being buried in a click handler.
 *
 * 1. **A refusal gives the words back.** When the agent says nothing,
 *    the operator's message goes back into the box and the reason is
 *    shown. A message that vanished with an error beside it would make
 *    the operator retype it, and a retry that re-sent it would send it
 *    twice.
 * 2. **A refusal never enters the history.** A turn the agent did not
 *    answer is not context: sending it back as history would teach the
 *    agent that it answered something it never answered.
 * 3. **The transcript is bounded.** The server keeps twenty turns; the
 *    page keeps a hundred, so a long conversation cannot grow the page
 *    without limit.
 */

export interface ChatTurn {
  role: 'user' | 'assistant'
  content: string
}

export interface ChatReply {
  reply: string
  error: string
}

export interface Transcript {
  text: string
  error: string
}

/** The turns kept in the page. The server bounds its own copy at 20. */
export const MAX_TURNS = 100

export type SendOutcome =
  | { kind: 'reply'; turns: ChatTurn[]; input: string; error: string }
  | { kind: 'refused'; turns: ChatTurn[]; input: string; error: string }

/**
 * What one send did to the conversation.
 *
 * `before` is the history as it was when the message was sent, so the
 * history that goes with a retry is the one that was actually asked.
 */
export function applyReply(before: ChatTurn[], message: string, out: ChatReply): SendOutcome {
  const text = String(message ?? '')
  const reply = String(out?.reply ?? '').trim()
  const error = String(out?.error ?? '').trim()

  if (!reply) {
    return {
      kind: 'refused',
      turns: before,
      input: text,
      error: error || 'the agent said nothing back',
    }
  }

  const asked = [...before, { role: 'user' as const, content: text }]
  const answered = [...asked, { role: 'assistant' as const, content: reply }]
  return {
    kind: 'reply',
    turns: answered.slice(-MAX_TURNS),
    input: '',
    // An answer that arrives with a warning keeps the warning: the
    // operator is told what the agent said AND what went wrong.
    error,
  }
}

/**
 * What a transcription did to the box.
 *
 * The words land in the box rather than being sent blind, so the
 * operator sees what was heard before it goes out -- a wrong
 * transcription is then something they can fix instead of something
 * they have to apologise for.
 */
export function applyTranscript(out: Transcript): { input: string; error: string } {
  const text = String(out?.text ?? '').trim()
  const error = String(out?.error ?? '').trim()
  if (!text) {
    return { input: '', error: error || 'nothing was heard in that recording' }
  }
  return { input: text, error }
}
