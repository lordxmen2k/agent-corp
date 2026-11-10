/**
 * LumiGreet - the whole PWA.
 *
 * One React tree, served from the same origin as the API, so the session
 * cookie is first-party by construction and every request uses a relative URL.
 *
 * Screens (all of them reachable, all of them plain HTML that a screen reader
 * can follow):
 *   /                     landing
 *   /invite/:token        invite preview (works signed out)
 *   /register             registration with a passkey
 *   /signin               sign in with a passkey
 *   /home                 your circles and today's prompt
 *   /circle/:id           the feed of one circle
 *   /settings             account settings
 *   /support              support requests
 *   /succession/:offerId  an owner or succession offer waiting on you
 *   /closed/:circleId     a circle that has closed
 *
 * House rules honoured here:
 *   - no name, email, phone or location is ever collected or stored;
 *   - invite tokens are never logged and never put in a URL we keep around;
 *   - the "this helped me" count is only ever shown to the author.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

/* ------------------------------------------------------------------ types */

interface SessionUser {
  id: string;
  username: string;
  isTest: boolean;
  termsVersion: string;
  createdAt: string;
}

interface SessionState {
  authenticated: boolean;
  user: SessionUser | null;
  circles: CircleSummary[];
}

interface CircleSummary {
  id: string;
  name: string;
  memberCount: number;
  maxMembers: number;
  role: 'owner' | 'member';
  status: 'active' | 'closing' | 'closed';
  seatHeldUntil: string | null;
  ownerOfferId: string | null;
  pendingSuccessionOfferId: string | null;
  lastActivityAt: string | null;
  warnedAt: string | null;
}

interface FeedPost {
  id: string;
  circleId: string;
  authorId: string;
  authorUsername: string;
  body: string;
  createdAt: string;
  expiresAt: string;
  helpedByMe: boolean;
  helpedCount: number | null; // only ever populated for the author
}

interface FeedPage {
  posts: FeedPost[];
  nextCursor: string | null;
  done: boolean;
  prompt: DailyPrompt | null;
  members: CircleMember[];
}

interface DailyPrompt {
  id: string;
  text: string;
  promptDate: string;
}

interface CircleMember {
  membershipId: string;
  userId: string;
  username: string;
  role: 'owner' | 'member';
  status: 'active' | 'left' | 'removed';
  joinedAt: string;
  seatHeldUntil: string | null;
}

interface InvitePreview {
  token: string;
  circleName: string;
  memberCount: number;
  maxMembers: number;
  createdAt: string;
  expiresAt: string;
  invitedUsername: string | null;
  valid: boolean;
  reason: string | null;
}

interface ApiError {
  message: string;
  code?: string;
  status: number;
  field?: string;
}

/* ----------------------------------------------------------------- client */

class LumiError extends Error {
  status: number;
  code?: string;
  field?: string;

  constructor(message: string, status: number, code?: string, field?: string) {
    super(message);
    this.name = 'LumiError';
    this.status = status;
    this.code = code;
    this.field = field;
  }
}

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method ?? 'GET').toUpperCase();
  if (init.body !== undefined && !headers.has('content-type')) {
    headers.set('content-type', 'application/json');
  }
  if (method !== 'GET' && method !== 'HEAD') {
    // CSRF protection: the API requires this header on every unsafe method.
    headers.set('x-lumigreet-csrf', '1');
  }
  const response = await fetch(`/api${path}`, {
    ...init,
    method,
    headers,
    credentials: 'same-origin',
  });
  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const body = (payload ?? {}) as { message?: string; error?: string; code?: string; field?: string };
    throw new LumiError(
      body.message ?? body.error ?? 'Something went wrong. Try again in a moment.',
      response.status,
      body.code,
      body.field,
    );
  }
  return (payload ?? {}) as T;
}

/* ------------------------------------------------------- base64url / webauthn */

function base64urlToBuffer(value: string): ArrayBuffer {
  const padded = value.replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(padded.padEnd(padded.length + ((4 - (padded.length % 4)) % 4), '='));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

function bufferToBase64url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i]);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function webauthnSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.PublicKeyCredential !== 'undefined' &&
    !!navigator.credentials
  );
}

/** Register a passkey. Returns the credential material the API must store. */
async function createPasskey(): Promise<Record<string, unknown>> {
  if (!webauthnSupported()) {
    throw new LumiError('This browser cannot use a passkey.', 400, 'passkey_unsupported');
  }
  const options = await api<{ options: PublicKeyCredentialCreationOptionsJSON }>(
    '/auth/registration/options',
    { method: 'POST', body: JSON.stringify({}) },
  );
  const publicKey = decodeCreationOptions(options.options);
  const credential = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential | null;
  if (!credential) throw new LumiError('No passkey was created.', 400, 'passkey_cancelled');
  return encodeCredential(credential);
}

/** Sign in with a passkey. */
async function getPasskeyAssertion(): Promise<Record<string, unknown>> {
  if (!webauthnSupported()) {
    throw new LumiError('This browser cannot use a passkey.', 400, 'passkey_unsupported');
  }
  const options = await api<{ options: PublicKeyCredentialRequestOptionsJSON }>(
    '/auth/signin/options',
    { method: 'POST', body: JSON.stringify({}) },
  );
  const publicKey = decodeRequestOptions(options.options);
  const assertion = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential | null;
  if (!assertion) throw new LumiError('No passkey was used.', 400, 'passkey_cancelled');
  return encodeAssertion(assertion);
}

interface PublicKeyCredentialCreationOptionsJSON {
  rp: { id: string; name: string };
  user: { id: string; name: string; displayName: string };
  challenge: string;
  pubKeyCredParams: { type: PublicKeyCredentialType; alg: number }[];
  timeout?: number;
  attestation?: AttestationConveyancePreference;
  authenticatorSelection?: AuthenticatorSelectionCriteria;
  excludeCredentials?: { id: string; type: PublicKeyCredentialType; transports?: AuthenticatorTransport[] }[];
}

interface PublicKeyCredentialRequestOptionsJSON {
  challenge: string;
  timeout?: number;
  rpId?: string;
  allowCredentials?: { id: string; type: PublicKeyCredentialType; transports?: AuthenticatorTransport[] }[];
  userVerification?: UserVerificationRequirement;
}

function decodeCreationOptions(options: PublicKeyCredentialCreationOptionsJSON): PublicKeyCredentialCreationOptions {
  return {
    ...options,
    challenge: base64urlToBuffer(options.challenge),
    user: { ...options.user, id: base64urlToBuffer(options.user.id) },
    excludeCredentials: (options.excludeCredentials ?? []).map((credential) => ({
      ...credential,
      id: base64urlToBuffer(credential.id),
    })),
  } as PublicKeyCredentialCreationOptions;
}

function decodeRequestOptions(options: PublicKeyCredentialRequestOptionsJSON): PublicKeyCredentialRequestOptions {
  return {
    ...options,
    challenge: base64urlToBuffer(options.challenge),
    allowCredentials: (options.allowCredentials ?? []).map((credential) => ({
      ...credential,
      id: base64urlToBuffer(credential.id),
    })),
  } as PublicKeyCredentialRequestOptions;
}

function encodeCredential(credential: PublicKeyCredential): Record<string, unknown> {
  const response = credential.response as AuthenticatorAttestationResponse;
  return {
    id: credential.id,
    rawId: bufferToBase64url(credential.rawId),
    type: credential.type,
    response: {
      clientDataJSON: bufferToBase64url(response.clientDataJSON),
      attestationObject: bufferToBase64url(response.attestationObject),
    },
    transports: typeof response.getTransports === 'function' ? response.getTransports() : [],
    clientExtensionResults: credential.getClientExtensionResults(),
  };
}

function encodeAssertion(assertion: PublicKeyCredential): Record<string, unknown> {
  const response = assertion.response as AuthenticatorAssertionResponse;
  return {
    id: assertion.id,
    rawId: bufferToBase64url(assertion.rawId),
    type: assertion.type,
    response: {
      clientDataJSON: bufferToBase64url(response.clientDataJSON),
      authenticatorData: bufferToBase64url(response.authenticatorData),
      signature: bufferToBase64url(response.signature),
      userHandle: response.userHandle ? bufferToBase64url(response.userHandle) : null,
    },
    clientExtensionResults: assertion.getClientExtensionResults(),
  };
}

/* ------------------------------------------------------------------ router */

type Route =
  | { name: 'landing' }
  | { name: 'invite'; token: string }
  | { name: 'register' }
  | { name: 'signin' }
  | { name: 'home' }
  | { name: 'circle'; circleId: string }
  | { name: 'settings' }
  | { name: 'support' }
  | { name: 'succession'; offerId: string }
  | { name: 'closed'; circleId: string };

function parseRoute(pathname: string, hash: string): Route {
  const fromHash = hash.startsWith('#') ? hash.slice(1) : hash;
  const raw = fromHash && fromHash.length > 1 ? fromHash : pathname;
  const path = raw.replace(/\/+$/, '') || '/';
  const parts = path.split('/').filter(Boolean);
  if (parts.length === 0) return { name: 'landing' };
  if (parts[0] === 'invite' && parts[1]) return { name: 'invite', token: parts[1] };
  if (parts[0] === 'register') return { name: 'register' };
  if (parts[0] === 'signin') return { name: 'signin' };
  if (parts[0] === 'home') return { name: 'home' };
  if (parts[0] === 'circle' && parts[1]) return { name: 'circle', circleId: parts[1] };
  if (parts[0] === 'settings') return { name: 'settings' };
  if (parts[0] === 'support') return { name: 'support' };
  if (parts[0] === 'succession' && parts[1]) return { name: 'succession', offerId: parts[1] };
  if (parts[0] === 'closed' && parts[1]) return { name: 'closed', circleId: parts[1] };
  return { name: 'landing' };
}

function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() =>
    parseRoute(window.location.pathname, window.location.hash),
  );
  useEffect(() => {
    const onChange = () => setRoute(parseRoute(window.location.pathname, window.location.hash));
    window.addEventListener('popstate', onChange);
    window.addEventListener('hashchange', onChange);
    return () => {
      window.removeEventListener('popstate', onChange);
      window.removeEventListener('hashchange', onChange);
    };
  }, []);
  return route;
}

function navigate(to: string): void {
  if (window.location.hash && to.startsWith('/')) {
    window.location.hash = to;
  } else {
    window.history.pushState({}, '', to);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }
}

/* -------------------------------------------------------------- utilities */

function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatUntil(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const minutes = Math.round((date.getTime() - Date.now()) / 60000);
  if (minutes <= 0) return 'now';
  if (minutes < 60) return `in ${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `in ${hours} h`;
  return `on ${date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`;
}

/* --------------------------------------------------------------- UI atoms */

function Notice({ kind, children }: { kind: 'error' | 'ok' | 'info'; children: React.ReactNode }) {
  return (
    <p className={`notice notice--${kind}`} role={kind === 'error' ? 'alert' : 'status'}>
      {children}
    </p>
  );
}

function Spinner({ label }: { label: string }) {
  return (
    <p className="muted" role="status">
      {label}
    </p>
  );
}

/* ------------------------------------------------------------------- app */

export default function App() {
  const route = useRoute();
  const [session, setSession] = useState<SessionState | null>(null);
  const [sessionError, setSessionError] = useState<string | null>(null);

  const refreshSession = useCallback(async () => {
    try {
      const state = await api<SessionState>('/session');
      setSession(state);
      setSessionError(null);
      return state;
    } catch (error) {
      setSession(null);
      setSessionError(error instanceof LumiError ? error.message : 'Could not load your session.');
      return null;
    }
  }, []);

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  const signedIn = Boolean(session?.authenticated);

  return (
    <div className="app">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <a
          className="brand"
          href="/home"
          onClick={(event) => {
            event.preventDefault();
            navigate('/home');
          }}
        >
          LumiGreet
        </a>
        <nav aria-label="Main">
          {signedIn ? (
            <>
              <a
                href="/home"
                onClick={(event) => {
                  event.preventDefault();
                  navigate('/home');
                }}
              >
                Home
              </a>
              <a
                href="/settings"
                onClick={(event) => {
                  event.preventDefault();
                  navigate('/settings');
                }}
              >
                Settings
              </a>
              <a
                href="/support"
                onClick={(event) => {
                  event.preventDefault();
                  navigate('/support');
                }}
              >
                Support
              </a>
              <button type="button" className="linkish" onClick={() => void signOut(refreshSession)}>
                Sign out
              </button>
            </>
          ) : (
            <>
              <a
                href="/signin"
                onClick={(event) => {
                  event.preventDefault();
                  navigate('/signin');
                }}
              >
                Sign in
              </a>
            </>
          )}
        </nav>
      </header>

      <main id="main" tabIndex={-1}>
        {sessionError ? <Notice kind="error">{sessionError}</Notice> : null}
        {session === null && !sessionError ? <Spinner label="Loading…" /> : null}

        {session !== null ? (
          <Router route={route} session={session} refreshSession={refreshSession} />
        ) : null}
      </main>

      <footer className="footer">
        <p>
          LumiGreet is a private circle. No ads, no tracking, no profiles. Posts disappear after 24
          hours.
        </p>
      </footer>
    </div>
  );
}

async function signOut(refresh: () => Promise<SessionState | null>): Promise<void> {
  try {
    await api('/auth/logout', { method: 'POST', body: JSON.stringify({}) });
  } catch {
    /* Signing out locally is enough if the request failed. */
  }
  await refresh();
  navigate('/');
}

interface RouterProps {
  route: Route;
  session: SessionState;
  refreshSession: () => Promise<SessionState | null>;
}

function Router({ route, session, refreshSession }: RouterProps) {
  switch (route.name) {
    case 'landing':
      return <Landing session={session} />;
    case 'invite':
      return <InvitePreviewScreen token={route.token} session={session} refreshSession={refreshSession} />;
    case 'register':
      return <RegisterScreen refreshSession={refreshSession} />;
    case 'signin':
      return <SignInScreen refreshSession={refreshSession} />;
    case 'home':
      return session.authenticated ? (
        <HomeScreen session={session} refreshSession={refreshSession} />
      ) : (
        <Landing session={session} />
      );
    case 'circle':
      return session.authenticated ? (
        <CircleScreen circleId={route.circleId} session={session} refreshSession={refreshSession} />
      ) : (
        <Landing session={session} />
      );
    case 'settings':
      return session.authenticated ? (
        <SettingsScreen session={session} refreshSession={refreshSession} />
      ) : (
        <Landing session={session} />
      );
    case 'support':
      return session.authenticated ? <SupportScreen /> : <Landing session={session} />;
    case 'succession':
      return session.authenticated ? (
        <SuccessionScreen offerId={route.offerId} refreshSession={refreshSession} />
      ) : (
        <Landing session={session} />
      );
    case 'closed':
      return <ClosedScreen circleId={route.circleId} />;
    default:
      return <Landing session={session} />;
  }
}

/* ---------------------------------------------------------------- landing */

function Landing({ session }: { session: SessionState }) {
  return (
    <section className="panel">
      <h1>A small circle, one thing a day</h1>
      <p className="lede">
        LumiGreet is a private room for up to five people you already know. You post one plain
        thing a day. It is there for 24 hours and then it is gone. No feed to scroll, no profile,
        no audience.
      </p>

      {session.authenticated ? (
        <p>
          <a
            className="button"
            href="/home"
            onClick={(event) => {
              event.preventDefault();
              navigate('/home');
            }}
          >
            Go to your circles
          </a>
        </p>
      ) : (
        <div className="stack">
          <p>
            <a
              className="button"
              href="/signin"
              onClick={(event) => {
                event.preventDefault();
                navigate('/signin');
              }}
            >
              Sign in with a passkey
            </a>
          </p>
          <p className="muted">
            You need an invite from someone already in a circle. Invites expire after seven days.
          </p>
        </div>
      )}

      <h2>What it does</h2>
      <ul className="plain">
        <li>One post a day, plain text, gone after 24 hours.</li>
        <li>One prompt a day, small and ordinary.</li>
        <li>One reaction, and only the author sees the count.</li>
        <li>A circle of at most five, with a clear way in and out.</li>
      </ul>

      <h2>What it does not do</h2>
      <ul className="plain">
        <li>No name, email, phone number or location is collected.</li>
        <li>No ads, no data sales, no third-party tracking.</li>
        <li>No search, no public profiles, no infinite feed.</li>
        <li>Nothing you write is kept after it expires.</li>
      </ul>
    </section>
  );
}

/* --------------------------------------------------------- invite preview */

function InvitePreviewScreen({
  token,
  session,
  refreshSession,
}: {
  token: string;
  session: SessionState;
  refreshSession: () => Promise<SessionState | null>;
}) {
  const [preview, setPreview] = useState<InvitePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api<InvitePreview>(`/invites/${encodeURIComponent(token)}`)
      .then((result) => {
        if (!cancelled) setPreview(result);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof LumiError ? err.message : 'This invite could not be read.');
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function accept(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await api('/invites/accept', {
        method: 'POST',
        body: JSON.stringify({ token }),
      });
      await refreshSession();
      navigate('/home');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The invite could not be accepted.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <h1>You have been invited</h1>
      {!preview && !error ? <Spinner label="Reading the invite…" /> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      {preview ? (
        <>
          <p className="lede">
            <strong>{preview.circleName}</strong> has {preview.memberCount} of {preview.maxMembers}{' '}
            members.
          </p>
          {!preview.valid ? (
            <Notice kind="error">{preview.reason ?? 'This invite cannot be used.'}</Notice>
          ) : (
            <>
              <p className="muted">
                This invite expires {formatWhen(preview.expiresAt)}
                {preview.invitedUsername ? ` and is meant for ${preview.invitedUsername}.` : '.'}
              </p>
              {session.authenticated ? (
                <button type="button" className="button" onClick={() => void accept()} disabled={busy}>
                  {busy ? 'Joining…' : 'Join this circle'}
                </button>
              ) : (
                <p>
                  <a
                    className="button"
                    href="/register"
                    onClick={(event) => {
                      event.preventDefault();
                      navigate('/register');
                    }}
                  >
                    Create your passkey to join
                  </a>
                </p>
              )}
            </>
          )}
        </>
      ) : null}
    </section>
  );
}

/* -------------------------------------------------------------- register */

const RESERVED_USERNAMES = new Set([
  'admin',
  'administrator',
  'root',
  'system',
  'support',
  'help',
  'lumigreet',
  'moderator',
  'official',
  'null',
  'undefined',
  'me',
  'you',
  'anonymous',
  'everyone',
  'circle',
]);

function RegisterScreen({ refreshSession }: { refreshSession: () => Promise<SessionState | null> }) {
  const [username, setUsername] = useState('');
  const [adult, setAdult] = useState(false);
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<'form' | 'passkey'>('form');

  const usernameError = useMemo(() => validateUsername(username, true), [username]);

  async function submit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setError(null);
    if (usernameError) {
      setError(usernameError);
      return;
    }
    if (!adult) {
      setError('LumiGreet is for adults. You have to be 18 or older.');
      return;
    }
    if (!acceptedTerms) {
      setError('Please accept the terms.');
      return;
    }
    setBusy(true);
    setStep('passkey');
    try {
      const credential = await createPasskey();
      await api('/auth/registration/verify', {
        method: 'POST',
        body: JSON.stringify({
          username: username.trim(),
          adult: true,
          termsVersion: TERMS_VERSION,
          credential,
        }),
      });
      await refreshSession();
      navigate('/home');
    } catch (err) {
      setStep('form');
      setError(err instanceof LumiError ? err.message : 'Registration did not finish. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <h1>Make a passkey</h1>
      <p className="lede">
        Your passkey lives in this device. We never see your fingerprint or face, and we never store
        anything biometric.
      </p>
      <form onSubmit={(event) => void submit(event)} noValidate>
        <label htmlFor="username">Username</label>
        <input
          id="username"
          name="username"
          autoComplete="username webauthn"
          value={username}
          onChange={(event) => setUsername(event.target.value)}
          aria-describedby="username-help"
          aria-invalid={username.length > 0 && Boolean(usernameError)}
          required
        />
        <p id="username-help" className="muted">
          3 to 20 characters. Letters, numbers and underscores. Upper and lower case count as the
          same name.
        </p>

        <label className="checkbox" htmlFor="adult">
          <input
            id="adult"
            type="checkbox"
            checked={adult}
            onChange={(event) => setAdult(event.target.checked)}
          />
          <span>I am 18 or older.</span>
        </label>

        <label className="checkbox" htmlFor="terms">
          <input
            id="terms"
            type="checkbox"
            checked={acceptedTerms}
            onChange={(event) => setAcceptedTerms(event.target.checked)}
          />
          <span>
            I accept the terms (version {TERMS_VERSION}) and the privacy note.
          </span>
        </label>

        {error ? <Notice kind="error">{error}</Notice> : null}

        <button type="submit" className="button" disabled={busy}>
          {busy ? 'Waiting for your device…' : step === 'passkey' ? 'Try again' : 'Create my passkey'}
        </button>
      </form>
      <p className="muted">
        Already have a passkey?{' '}
        <a
          href="/signin"
          onClick={(event) => {
            event.preventDefault();
            navigate('/signin');
          }}
        >
          Sign in
        </a>
        .
      </p>
    </section>
  );
}

const TERMS_VERSION = '2025-01';

/**
 * Username rules, mirrored from the server so the form can explain itself
 * before a round trip. The server checks again; this is a courtesy, not a gate.
 */
export function validateUsername(value: string, allowEmpty = false): string | null {
  const trimmed = value.trim();
  if (trimmed.length === 0) return allowEmpty ? null : 'Choose a username.';
  if (trimmed.length < 3 || trimmed.length > 20) {
    return 'A username is 3 to 20 characters.';
  }
  if (!/^[A-Za-z0-9_]+$/.test(trimmed)) {
    return 'Use letters, numbers and underscores only.';
  }
  if (RESERVED_USERNAMES.has(trimmed.toLowerCase())) {
    return 'That username is reserved.';
  }
  return null;
}

/* --------------------------------------------------------------- sign in */

function SignInScreen({ refreshSession }: { refreshSession: () => Promise<SessionState | null> }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const assertion = await getPasskeyAssertion();
      await api('/auth/signin/verify', {
        method: 'POST',
        body: JSON.stringify({ assertion }),
      });
      await refreshSession();
      navigate('/home');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'That did not sign you in. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <h1>Sign in</h1>
      <p className="lede">Use the passkey on this device.</p>
      <form onSubmit={(event) => void submit(event)}>
        {error ? <Notice kind="error">{error}</Notice> : null}
        <button type="submit" className="button" disabled={busy}>
          {busy ? 'Waiting for your device…' : 'Use my passkey'}
        </button>
      </form>
    </section>
  );
}

/* ------------------------------------------------------------------ home */

function HomeScreen({
  session,
  refreshSession,
}: {
  session: SessionState;
  refreshSession: () => Promise<SessionState | null>;
}) {
  const [prompt, setPrompt] = useState<DailyPrompt | null>(null);
  const [creating, setCreating] = useState(false);
  const [circleName, setCircleName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    api<{ prompt: DailyPrompt | null }>('/prompt/today')
      .then((result) => setPrompt(result.prompt))
      .catch(() => setPrompt(null));
  }, []);

  async function createCircle(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const name = circleName.trim();
    if (name.length < 2 || name.length > 60) {
      setError('Give the circle a name of 2 to 60 characters.');
      return;
    }
    setCreating(true);
    try {
      const result = await api<{ circle: CircleSummary }>('/circles', {
        method: 'POST',
        body: JSON.stringify({ name }),
      });
      await refreshSession();
      navigate(`/circle/${result.circle.id}`);
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The circle could not be created.');
    } finally {
      setCreating(false);
    }
  }

  return (
    <section className="panel">
      <h1>Hello, {session.user?.username}</h1>

      {prompt ? (
        <div className="prompt">
          <p className="prompt__label">Today&rsquo;s prompt</p>
          <p className="prompt__text">{prompt.text}</p>
          <p className="muted">You can skip it. Nothing breaks if you do.</p>
        </div>
      ) : (
        <p className="muted">There is no prompt today.</p>
      )}

      <h2>Your circles</h2>
      {session.circles.length === 0 ? (
        <p className="muted">You are not in a circle yet.</p>
      ) : (
        <ul className="circles">
          {session.circles.map((circle) => (
            <li key={circle.id}>
              <a
                href={`/circle/${circle.id}`}
                onClick={(event) => {
                  event.preventDefault();
                  navigate(`/circle/${circle.id}`);
                }}
              >
                {circle.name}
              </a>
              <span className="muted">
                {' '}
                {circle.memberCount}/{circle.maxMembers} members
                {circle.role === 'owner' ? ' · you own this' : ''}
              </span>
              {circle.status !== 'active' ? (
                <span className="muted"> · {circle.status}</span>
              ) : null}
              {circle.seatHeldUntil ? (
                <span className="muted"> · your seat is held until {formatWhen(circle.seatHeldUntil)}</span>
              ) : null}
              {circle.pendingSuccessionOfferId ? (
                <span className="muted"> · there is an offer waiting on you</span>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      <h2>Start a circle</h2>
      <form onSubmit={(event) => void createCircle(event)} noValidate>
        <label htmlFor="circle-name">Circle name</label>
        <input
          id="circle-name"
          value={circleName}
          onChange={(event) => setCircleName(event.target.value)}
          maxLength={60}
        />
        {error ? <Notice kind="error">{error}</Notice> : null}
        {notice ? <Notice kind="ok">{notice}</Notice> : null}
        <button type="submit" className="button" disabled={creating}>
          {creating ? 'Creating…' : 'Create the circle'}
        </button>
      </form>
    </section>
  );
}

/* ---------------------------------------------------------------- circle */

function CircleScreen({
  circleId,
  session,
  refreshSession,
}: {
  circleId: string;
  session: SessionState;
  refreshSession: () => Promise<SessionState | null>;
}) {
  const [page, setPage] = useState<FeedPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [body, setBody] = useState('');
  const [posting, setPosting] = useState(false);
  const [showInvite, setShowInvite] = useState(false);
  const [inviteLink, setInviteLink] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [firstPostDone, setFirstPostDone] = useState(false);
  const cursorRef = useRef<string | null>(null);

  const load = useCallback(
    async (reset: boolean) => {
      setError(null);
      try {
        const query = reset ? '' : cursorRef.current ? `?cursor=${encodeURIComponent(cursorRef.current)}` : '';
        const result = await api<FeedPage>(`/circles/${encodeURIComponent(circleId)}/feed${query}`);
        setPage((previous) =>
          previous && !reset
            ? { ...result, posts: [...previous.posts, ...result.posts] }
            : result,
        );
        cursorRef.current = result.nextCursor;
      } catch (err) {
        setError(err instanceof LumiError ? err.message : 'The circle could not be loaded.');
      }
    },
    [circleId],
  );

  useEffect(() => {
    cursorRef.current = null;
    void load(true);
  }, [load]);

  async function submitPost(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    const text = body.trim();
    if (!text) return;
    if (text.length > 1000) {
      setError('A post is at most 1000 characters.');
      return;
    }
    setPosting(true);
    setError(null);
    try {
      await api(`/circles/${encodeURIComponent(circleId)}/posts`, {
        method: 'POST',
        body: JSON.stringify({ body: text }),
      });
      setBody('');
      setFirstPostDone(true);
      cursorRef.current = null;
      await load(true);
      // The push permission is only asked for after the first post.
      await maybeAskForPush();
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'Your post was not sent.');
    } finally {
      setPosting(false);
    }
  }

  async function toggleHelped(postId: string): Promise<void> {
    setBusyAction(postId);
    try {
      await api(`/posts/${encodeURIComponent(postId)}/helped`, { method: 'POST', body: '{}' });
      await load(true);
      cursorRef.current = null;
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'That did not go through.');
    } finally {
      setBusyAction(null);
    }
  }

  async function deletePost(postId: string): Promise<void> {
    setBusyAction(postId);
    try {
      await api(`/posts/${encodeURIComponent(postId)}`, { method: 'DELETE' });
      await load(true);
      cursorRef.current = null;
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The post was not deleted.');
    } finally {
      setBusyAction(null);
    }
  }

  async function reportPost(postId: string): Promise<void> {
    setBusyAction(postId);
    try {
      await api('/reports', {
        method: 'POST',
        body: JSON.stringify({ postId, reason: 'Something in this post needs a second look.' }),
      });
      setNotice('Thank you. A person will look at it.');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The report was not sent.');
    } finally {
      setBusyAction(null);
    }
  }

  async function leave(): Promise<void> {
    setBusyAction('leave');
    try {
      await api(`/circles/${encodeURIComponent(circleId)}/leave`, { method: 'POST', body: '{}' });
      await refreshSession();
      navigate('/home');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'You could not leave the circle.');
    } finally {
      setBusyAction(null);
    }
  }

  async function rejoin(): Promise<void> {
    setBusyAction('rejoin');
    try {
      await api(`/circles/${encodeURIComponent(circleId)}/rejoin`, { method: 'POST', body: '{}' });
      await refreshSession();
      await load(true);
      cursorRef.current = null;
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'You could not rejoin.');
    } finally {
      setBusyAction(null);
    }
  }

  async function makeInvite(): Promise<void> {
    setBusyAction('invite');
    try {
      const result = await api<{ inviteUrl: string }>(`/circles/${encodeURIComponent(circleId)}/invites`, {
        method: 'POST',
        body: '{}',
      });
      setInviteLink(result.inviteUrl);
      setShowInvite(true);
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The invite could not be made.');
    } finally {
      setBusyAction(null);
    }
  }

  const members = page?.members ?? [];
  const activeMembers = members.filter((member) => member.status === 'active');
  const myMembership = members.find(
    (member) => member.userId === session.user?.id,
  );
  const isOwner = myMembership?.role === 'owner';
  const seatHeld = Boolean(myMembership && myMembership.status !== 'active' && myMembership.seatHeldUntil);
  const canRejoin = Boolean(myMembership && myMembership.status === 'left' && myMembership.seatHeldUntil);

  return (
    <section className="panel">
      {!page ? <Spinner label="Loading the circle…" /> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      {notice ? <Notice kind="ok">{notice}</Notice> : null}

      {page ? (
        <>
          <h1>Circle</h1>
          {page.prompt ? (
            <div className="prompt">
              <p className="prompt__label">Today&rsquo;s prompt</p>
              <p className="prompt__text">{page.prompt.text}</p>
            </div>
          ) : null}

          {seatHeld ? (
            <Notice kind="info">
              You left this circle. Your seat is held until {formatWhen(myMembership!.seatHeldUntil!)}.
            </Notice>
          ) : null}

          {myMembership && myMembership.status === 'active' ? (
            <form className="composer" onSubmit={(event) => void submitPost(event)} noValidate>
              <label htmlFor="post-body">Write one thing</label>
              <textarea
                id="post-body"
                value={body}
                onChange={(event) => setBody(event.target.value)}
                maxLength={1000}
                rows={4}
                placeholder="Plain text. It goes away tomorrow."
              />
              <p className="muted">
                {body.length}/1000 characters. Visible to {activeMembers.length} member
                {activeMembers.length === 1 ? '' : 's'} for 24 hours.
              </p>
              <button type="submit" className="button" disabled={posting || body.trim().length === 0}>
                {posting ? 'Posting…' : 'Post'}
              </button>
            </form>
          ) : null}

          {canRejoin ? (
            <p>
              <button type="button" className="button" onClick={() => void rejoin()} disabled={busyAction === 'rejoin'}>
                Rejoin this circle
              </button>
            </p>
          ) : null}

          <h2>Today&rsquo;s posts</h2>
          {page.posts.length === 0 ? (
            <p className="muted">Nothing yet today.</p>
          ) : (
            <ol className="feed">
              {page.posts.map((post) => {
                const mine = post.authorId === session.user?.id;
                return (
                  <li key={post.id} className="post">
                    <p className="post__meta">
                      <span className="post__author">{mine ? 'You' : post.authorUsername}</span>
                      <span className="muted"> · {formatWhen(post.createdAt)}</span>
                    </p>
                    <p className="post__body">{post.body}</p>
                    <p className="post__actions">
                      <button
                        type="button"
                        className="linkish"
                        onClick={() => void toggleHelped(post.id)}
                        disabled={busyAction === post.id}
                        aria-pressed={post.helpedByMe}
                      >
                        {post.helpedByMe ? 'Undo' : 'This helped me'}
                      </button>
                      {mine && typeof post.helpedCount === 'number' ? (
                        <span className="muted">
                          {' '}
                          · {post.helpedCount} {post.helpedCount === 1 ? 'person' : 'people'} found this
                          helpful
                        </span>
                      ) : null}
                      {mine ? (
                        <>
                          <span aria-hidden="true"> · </span>
                          <button
                            type="button"
                            className="linkish"
                            onClick={() => void deletePost(post.id)}
                            disabled={busyAction === post.id}
                          >
                            Delete
                          </button>
                        </>
                      ) : (
                        <>
                          <span aria-hidden="true"> · </span>
                          <button
                            type="button"
                            className="linkish"
                            onClick={() => void reportPost(post.id)}
                            disabled={busyAction === post.id}
                          >
                            Report
                          </button>
                        </>
                      )}
                    </p>
                  </li>
                );
              })}
            </ol>
          )}

          {page.done ? <p className="muted end-of-feed">That&rsquo;s everything for today.</p> : null}

          {members.length > 0 ? (
            <>
              <h2>Members</h2>
              <ul className="plain">
                {members.map((member) => (
                  <li key={member.membershipId}>
                    {member.username}
                    {member.role === 'owner' ? ' (owner)' : ''}
                    {member.status !== 'active' ? ` — ${member.status}` : ''}
                  </li>
                ))}
              </ul>
            </>
          ) : null}

          {isOwner && myMembership?.status === 'active' ? (
            <>
              <h2>Invites</h2>
              <p>
                <button type="button" className="button" onClick={() => void makeInvite()} disabled={busyAction === 'invite'}>
                  Make an invite link
                </button>
              </p>
              {showInvite && inviteLink ? (
                <>
                  <label htmlFor="invite-link">Invite link</label>
                  <input id="invite-link" readOnly value={inviteLink} onFocus={(event) => event.currentTarget.select()} />
                  <p className="muted">
                    It works once and it stops working after seven days. Send it to one person.
                  </p>
                </>
              ) : null}
            </>
          ) : null}

          {myMembership?.status === 'active' ? (
            <p>
              <button type="button" className="button button--quiet" onClick={() => void leave()} disabled={busyAction === 'leave'}>
                Leave this circle
              </button>
            </p>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

/* ----------------------------------------------------------- push helper */

async function maybeAskForPush(): Promise<void> {
  try {
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) return;
    if (Notification.permission !== 'default') return;
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') return;
    const registration = await navigator.serviceWorker.ready;
    const subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: await vapidKeyBytes(),
    });
    await api('/push/subscribe', {
      method: 'POST',
      body: JSON.stringify({ subscription: subscription.toJSON() }),
    });
  } catch {
    /* A refused or failed permission is fine. The circle still works. */
  }
}

let vapidKeyCache: Uint8Array | null = null;

async function vapidKeyBytes(): Promise<Uint8Array> {
  if (vapidKeyCache) return vapidKeyCache;
  const result = await api<{ publicKey: string }>('/push/key');
  vapidKeyCache = base64urlToBuffer(result.publicKey) as Uint8Array;
  return vapidKeyCache;
}

/* -------------------------------------------------------------- settings */

function SettingsScreen({
  session,
  refreshSession,
}: {
  session: SessionState;
  refreshSession: () => Promise<SessionState | null>;
}) {
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmText, setConfirmText] = useState('');

  async function enablePush(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await maybeAskForPush();
      setNotice('Push is on. One message a day, at a fixed time in your own evening.');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'Push could not be turned on.');
    } finally {
      setBusy(false);
    }
  }

  async function deleteAccount(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await api('/account', {
        method: 'DELETE',
        body: JSON.stringify({ confirm: confirmText }),
      });
      await refreshSession();
      navigate('/');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The account was not deleted.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <h1>Settings</h1>
      <dl className="facts">
        <dt>Username</dt>
        <dd>{session.user?.username}</dd>
        <dt>Terms version</dt>
        <dd>{session.user?.termsVersion}</dd>
        <dt>Member since</dt>
        <dd>{session.user?.createdAt ? formatWhen(session.user.createdAt) : '—'}</dd>
      </dl>

      <h2>Daily push</h2>
      <p className="muted">
        One message a day, at a coarse local time you can predict. It says that something is
        waiting. It never carries your content.
      </p>
      <button type="button" className="button" onClick={() => void enablePush()} disabled={busy}>
        Turn on the daily push
      </button>

      <h2>Delete your account</h2>
      <p className="muted">
        This removes your passkey, your posts and your memberships. Circles you leave start looking
        for a new owner.
      </p>
      <label htmlFor="confirm">Type your username to confirm</label>
      <input id="confirm" value={confirmText} onChange={(event) => setConfirmText(event.target.value)} />
      {notice ? <Notice kind="ok">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      <p>
        <button
          type="button"
          className="button button--quiet"
          onClick={() => void deleteAccount()}
          disabled={busy || confirmText.trim() !== session.user?.username}
        >
          Delete my account
        </button>
      </p>
    </section>
  );
}

/* --------------------------------------------------------------- support */

function SupportScreen() {
  const [message, setMessage] = useState('');
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api('/support', { method: 'POST', body: JSON.stringify({ message: message.trim() }) });
      setSent(true);
      setMessage('');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'The message was not sent.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <h1>Support</h1>
      <p className="lede">
        If something is wrong with a circle, write here. We read every message. We do not ask for
        your email, and we do not keep what you write longer than we need to.
      </p>
      {sent ? <Notice kind="ok">Thank you. A person will read it.</Notice> : null}
      <form onSubmit={(event) => void submit(event)} noValidate>
        <label htmlFor="support-message">Message</label>
        <textarea
          id="support-message"
          rows={6}
          value={message}
          onChange={(event) => setMessage(event.target.value)}
          maxLength={2000}
        />
        {error ? <Notice kind="error">{error}</Notice> : null}
        <button type="submit" className="button" disabled={busy || message.trim().length === 0}>
          {busy ? 'Sending…' : 'Send'}
        </button>
      </form>
    </section>
  );
}

/* ------------------------------------------------------------ succession */

function SuccessionScreen({
  offerId,
  refreshSession,
}: {
  offerId: string;
  refreshSession: () => Promise<SessionState | null>;
}) {
  const [offer, setOffer] = useState<{
    id: string;
    circleId: string;
    circleName: string;
    kind: 'owner_reclaim' | 'succession';
    expiresAt: string;
    position: number;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ offer: typeof offer }>(`/succession/offers/${encodeURIComponent(offerId)}`)
      .then((result) => setOffer(result.offer))
      .catch((err: unknown) =>
        setError(err instanceof LumiError ? err.message : 'That offer could not be read.'),
      );
  }, [offerId]);

  async function respond(accept: boolean): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await api(`/succession/offers/${encodeURIComponent(offerId)}/respond`, {
        method: 'POST',
        body: JSON.stringify({ accept }),
      });
      await refreshSession();
      navigate('/home');
    } catch (err) {
      setError(err instanceof LumiError ? err.message : 'That did not go through.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <h1>An offer is waiting</h1>
      {!offer && !error ? <Spinner label="Reading the offer…" /> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      {offer ? (
        <>
          <p className="lede">
            {offer.kind === 'owner_reclaim'
              ? 'The person who owned this circle left. You can take it back for the next day.'
              : `The person who owned this circle left. You are next in line to own it.`}
          </p>
          <p className="muted">
            {offer.circleName} · you have until {formatWhen(offer.expiresAt)} to answer.
          </p>
          <p>
            <button type="button" className="button" onClick={() => void respond(true)} disabled={busy}>
              Take it on
            </button>{' '}
            <button
              type="button"
              className="button button--quiet"
              onClick={() => void respond(false)}
              disabled={busy}
            >
              Not me
            </button>
          </p>
        </>
      ) : null}
    </section>
  );
}

/* --------------------------------------------------------------- closure */

function ClosedScreen({ circleId }: { circleId: string }) {
  return (
    <section className="panel">
      <h1>This circle has closed</h1>
      <p className="lede">
        It did not have enough people left in it, so it closed. The posts are gone and the invites
        stop working. There is nothing to do, and nothing you missed that we can bring back.
      </p>
      <p className="muted">Circle reference: {circleId.slice(0, 8)}</p>
      <p>
        <a
          className="button"
          href="/home"
          onClick={(event) => {
            event.preventDefault();
            navigate('/home');
          }}
        >
          Back to your circles
        </a>
      </p>
    </section>
  );
}

export type { ApiError, CircleMember, CircleSummary, FeedPage, FeedPost, InvitePreview, SessionState };
