# Neuragreet — Project Overview & System Specification

**Version 1.0 — 26 October 2026**
**Status: for review**

---

## Executive Summary

Neuragreet is a zero-log, ad-free, sponsor-funded social protocol for
raw human thought. It is a web-first platform: there is no app to
download, no install, no binary, and no account to create before you can
read what somebody actually meant. The product is the protocol, and the
protocol runs at neuragreet.com.

The core mechanic is a **15-second window**. Each tile presents one
thought — a single written statement, optionally paired with a
15-second visual — and then rolls away. There is no infinite feed, no
"see more", no pull-to-refresh, and no algorithmic ranking. A thought
arrives, registers, and leaves. That is deliberate: the product is
built to interrupt the compulsive loop of modern social media rather
than to optimise for time-on-site.

Neuragreet is free to use and carries no subscription wall. It is paid
for by institutional sponsors, who fund the network backbone in exchange
for transparent brand placement **outside** the personal content
stream. Participation in the compute layer earns interaction tokens for
users, so the cost of running the protocol is carried by the parties
who benefit from it, and by the people who contribute spare compute.

This document specifies what Neuragreet is, how the protocol behaves,
how the security and privacy architecture is enforced, and what the
delivery stack looks like.

---

## The Anti-Scroll Paradigm

Modern social media is engineered for retention. Feeds are infinite,
frictionless and unpredictable; reward schedules are variable; every
interaction is profiled and monetised. The result is an application
that people use compulsively and rarely enjoy.

Neuragreet inverts that. Three properties do the work:

1. **The 15-second window.** Exposure to any one thought is strictly
   timed. A tile is visible for fifteen seconds, then it is replaced.
   The bound is cognitive, not technical: it gives the reader a defined
   window in which to think, and then it releases them.
2. **Intentional processing.** Because there is no backlog, a reader
   cannot fall behind and cannot binge. Each thought gets attention on
   its own terms, which mirrors how human memory actually works — one
   thing at a time, then done.
3. **Human-centric identity.** Every tile carries a real human
   motivation behind it. There are no follower counts, no vanity
   metrics, no engagement ladders, and no corporate accounts inside the
   stream.

The manifesto line is the product in one sentence: *15 seconds feels
like a thought. And that makes people think.*

---

## Token Economics & the Compute Model

Neuragreet replaces advertising and subscription walls with an
anonymous micro-task compute exchange.

**Task-for-token economy.** Users may contribute light cryptographic
validation or other micro-compute tasks and receive interaction tokens
in return. The tokens fuel participation in the decentralised
infrastructure that carries the protocol. The exchange is anonymous by
construction: a token is earned by work, not by identity, so the
economic layer does not need to know who anyone is.

**Sponsor-funded layer.** Protocol operating costs are underwritten by
neutral institutional grants and structural sponsors. Sponsors fund the
network backbone and receive transparent brand placement outside the
personal content stream. Sponsor placement never appears in the stream
itself, so the funding model cannot contaminate the content.

**No subscription friction.** Anyone can reach neuragreet.com in a
modern browser. No credit card, no email address, no personal profile.
There is no paywall between a reader and a thought.

---

## Security, Privacy and the Zero-Log Architecture

Privacy in Neuragreet is a property of the protocol, not a setting in a
privacy policy.

**Zero-log infrastructure.** The backend retains no personal data, no
browsing history, no behavioural logs and no persistent tracking
cookies. State is strictly ephemeral: a session exists while it is
being used and is gone when the connection closes. There is no
database of users to breach because there is no table of users.

**Hardware-attested anti-bot verification.** Visual CAPTCHAs and
behavioural tracking scripts are absent entirely — both of them work by
collecting data about the reader, which the zero-log rule forbids.
Bot prevention instead relies on WebAuthn hardware security keys,
biometric passkeys, device sensor entropy, and cryptographic compute
friction. A reader proves they are present rather than proving they
are human by describing their humanity.

**HMAC ephemeral sessions.** Every interaction runs inside a stateless,
HMAC-signed session that expires on disconnect. The signature proves the
session was issued by the protocol; it carries no identity, and it
leaves no footprint once the connection ends.

---

## Technical Stack & Web-First Delivery

**Zero-install web protocol.** Neuragreet is loaded directly from the
browser and executed as a lightweight Progressive Web App backed by
modern WebAssembly client runtimes. There is no native application to
distribute, no store listing, and no install step to talk a user
through.

**Instant passkey auth.** Authentication completes in milliseconds
using device biometrics (FaceID or TouchID) or a physical hardware
security token. Because the passkey is the identity, there is no
password to reuse, no password reset flow, and no phishing target that
looks like a login page.

**Responsive visual rendering.** Background tiles, typography and the
optional 15-second visual assets render smoothly across desktop and
mobile browsers. The 15-second window is enforced on every form
factor, so the anti-scroll property does not depend on the device.

---

## Product Vision & Roadmap Summary

Neuragreet is a blueprint for high-trust, low-friction expression: a
place where a thought is given fifteen seconds and a person is given
their attention back.

The roadmap follows from the protocol:

- **Phase 1 — the protocol.** The 15-second stream, passkey entry,
  zero-log sessions, and the token-for-compute exchange, all running at
  neuragreet.com.
- **Phase 2 — the network.** Decentralised backbone funded by sponsors,
  with brand placement held outside the content stream.
- **Phase 3 — the surface.** Richer 15-second visual and ambient
  media, deeper WebAssembly client runtimes, and wider device
  coverage for the hardware-attested path.

The measure of success is not time spent. It is the number of people
who close the tab and feel they were given something back.
