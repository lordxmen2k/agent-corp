# Northgate Freight API: migrating from v1 to v2

This guide is for the engineer who owns the Northgate integration on the
customer side. It covers what changes between v1 and v2, how to run the
cutover, and how to go back if the cutover goes wrong. The step-by-step
checklist is a separate file, `cutover-checklist.md`; this guide explains
what each step means, and the checklist is what you tick.

## Pre-flight

Do all of this before the change window opens, and do not start the cutover
until every line is true.

**Base URL.** The old base URL is `https://api.northgate.test/v1` and the new
one is `https://api.northgate.test/v2`. Both are served during the cutover
window, so the change itself is one value in your configuration.

**Authentication.** v1 authenticates with an API key in the `X-Northgate-Key`
header. v2 authenticates with a bearer token in the `Authorization` header.
The old key keeps working for the length of the cutover window, so you do not
have to issue a new secret in the middle of the night: send the key as
`Authorization: Bearer <key>` during the window and move the real token over
afterwards, once you have confirmed the integration still authenticates.

**Endpoints that are gone.** v2 removes three endpoints. Any call to them
after the cutover is a failure, not a deprecation:

- `GET /shipments/{id}/eta`
- `POST /shipments/{id}/cancel`
- `GET /carriers/{id}/score`

If your integration calls any of them, that call has to be removed or
replaced before the cutover. There is no v2 equivalent to point them at.

**Fields that are renamed.** Two response fields change name and nothing else
about them changes:

- `shipment.reference` becomes `shipment.tracking_ref`
- `shipment.priority` becomes `shipment.service_level`

**Rate limiting.** v1 answered a throttled request with an empty list, which
is easy to mistake for "no data". v2 answers with HTTP 429 and a
`Retry-After` header. Your client must read 429 as "come back later" and
wait for the interval in `Retry-After`, rather than treating the response as
an empty result and writing nothing to your database.

**Window.** The cutover window is two hours, from 02:00 to 04:00 UTC, and
that is also the engineer's change window. Everything on the checklist has to
fit inside those two hours, which is why the pre-flight work happens before
the window opens.

## Cutover

Work through `cutover-checklist.md` in order. The shape of the change is
deliberately small: one configuration value, one header, two field names, one
status code.

1. Freeze your own releases. Nothing ships into the integration during the
   window.
2. Change the base URL to `https://api.northgate.test/v2`.
3. Change the authentication header to `Authorization: Bearer <token>`.
4. Rename the two fields in your reader: `reference` to `tracking_ref`,
   `priority` to `service_level`.
5. Add 429 handling with `Retry-After` before you start sending real traffic.
6. Send a small amount of real traffic and check it end to end: the
   shipments you receive carry `tracking_ref` and `service_level`, the
   responses are 429s rather than empty lists when you are throttled, and
   nothing in your logs is a 401.
7. Keep the old key available and keep the v1 URL in your configuration
   notes. Both are your way back.

The whole window is two hours. If you are still changing code at 03:30, stop
changing code and go back.

## Rollback

Rollback is deliberately cheap, and it is why the window is two hours rather
than a maintenance window with no end.

1. Point the base URL back at `https://api.northgate.test/v1`. v1 stays
   served for the whole window.
2. Send the key back in the `X-Northgate-Key` header.
3. Read `shipment.reference` and `shipment.priority` again. The old field
   names come back with the old base URL, so the reader has to change back
   with it.
4. Stop treating 429 as a rate-limit answer, because v1 answers with an
   empty list again.

Rollback leaves no residue to clean up in Northgate's systems: no records are
created by the change, no subscriptions are modified, and the key is not
revoked by pointing the URL back. The only residue is in your own
configuration, which is the thing you change twice.

After a rollback, the migration is not finished, it is deferred. Re-run the
pre-flight with the two field renames and the 429 handling in place, and book
another window.
