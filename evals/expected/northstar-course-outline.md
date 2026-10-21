# Northstar — writing useful API documentation (six-week course)

## Overview

Most API documentation is written for the person who wrote the API. This
course is for the person who has to use it at four in the afternoon,
under time pressure, with no one to ask.

Over six weeks, participants move from writing reference prose to
shipping documentation that a developer can debug against. The course is
built around one artefact — a real, publicly documented API — and every
module improves it. There is no final exam and no theory modules; the
assessment is the documentation itself.

## Module 1 — What the reader is actually doing

**Topic:** the three things a reader does with a reference page, and how
to tell which one they are doing.

**Objectives:** the participant can identify a reader's intent from the
page they landed on; can explain why "read the docs" is not a single
task; can write an opening paragraph that names the reader's goal.

**Exercise:** take three pages of a real API reference and rewrite the
opening of each for a different intent — setting up, recovering from an
error, and checking a value.

## Module 2 — The shape of a reference entry

**Topic:** parameters, types, defaults, required-ness, and the order in
which a reader consumes them.

**Objectives:** the participant can write a parameter table that is
scannable in one pass; can state the difference between "optional" and
"has a default"; can decide when a parameter deserves its own example
rather than a row in a table.

**Exercise:** document the parameters of one real endpoint, then mark
which three a reader will actually look up first and justify the order.

## Module 3 — Errors that can be acted on

**Topic:** error codes as a decision tree rather than a list.

**Objectives:** the participant can write an error section that tells a
reader what to do next; can distinguish a transport error from a
validation error from a state error; can document the retryable errors
separately from the fatal ones.

**Exercise:** take a real API's error list and rewrite it as "if you see
X, do Y" entries, then cut anything that has no Y.

## Module 4 — Examples that actually run

**Topic:** the difference between an example that illustrates and an
example that executes.

**Objectives:** the participant can produce a copy-pasteable example that
works against a sandbox; can keep the example and the reference in sync
automatically; can cut an example down to the shortest thing that still
demonstrates the point.

**Exercise:** write one runnable example per endpoint for a real API and
wire it into a test that fails when the example stops working.

## Module 5 — Reference and narrative together

**Topic:** when a guide is the right format and when a reference is, and
how to write the first three paragraphs of a guide.

**Objectives:** the participant can decide what belongs in a guide versus
a reference page; can write a task-oriented guide opening that gets the
reader to a first success; can link a guide into the reference without
duplicating it.

**Exercise:** take a real API and produce a two-page getting-started
guide that ends with a working call.

## Module 6 — Maintenance and drift

**Topic:** keeping documentation true as the code changes.

**Objectives:** the participant can automate at least one check that
catches drift between code and docs; can write a deprecation notice a
reader can act on; can hand documentation over to a team that will
maintain it.

**Exercise:** add an automated check to a real repository that fails
when a documented parameter no longer exists, and demonstrate it firing
on a deliberate break.

## Assessment

The final piece of work is a documentation set for a real API, submitted
in week six: one reference section per endpoint, one error section for
the whole API, one task guide, and at least one automated drift check.

It is marked on four criteria, each scored out of five:

1. **Can a reader find the thing they need?** A reviewer who has never
   seen the API must locate a specified parameter, a specified error
   code and a specified example within a minute each.
2. **Is it actionable?** Every error entry and every parameter states
   what the reader should do, not only what is true.
3. **Do the examples run?** A reviewer clones the repository and runs
   them. An example that fails to run is a failed example.
4. **Will it stay true?** At least one automated check catches drift, and
   the reviewer confirms it fires on a deliberate break.

A participant who does not reach 12 out of 20 redoes the reference
section only, in week seven, with the reviewer's notes as the brief.

## Resources

- **The API Documentation Guide**, by Tom Johnson — for the structure of
  a reference page.
- **Write the Docs** conference talks on error documentation and
  examples — the annual conference publishes every session.
- **Google's API Improvement Guide** — for the specific, testable advice
  on parameter tables, error formats and examples.
- **A live sandbox API** for the course's API, with a key issued in week
  one and a rate limit high enough to complete every exercise.
