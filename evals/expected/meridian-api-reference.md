# Meridian freight platform — API reference

Meridian is a freight booking platform for shippers and carriers. This
reference covers the public REST API: creating bookings, querying them,
and managing the documents that go with them.

All requests and responses are JSON. There is no SOAP or XML binding.

## Base URL

```
https://api.meridianfreight.test/v1
```

Every endpoint below is relative to that base URL. For example, listing
bookings is `GET https://api.meridianfreight.test/v1/bookings`.

Sandbox traffic uses `https://sandbox.meridianfreight.test/v1` and
behaves identically, except that no real shipment is ever created and
the booking references always begin with `sb_` rather than `bk_`.

## Authentication

Authentication is a bearer token sent in the `Authorization` header:

```
Authorization: Bearer mrd_live_xxxxxxxxxxxxxxxx
```

Tokens are created in the Meridian dashboard under **Settings → API
tokens**. A token can be given a scope set — for example `bookings:read`
and `bookings:write` — and can only do what its scopes allow. A request
with a token that lacks the required scope is rejected with `403`.

A token is shown once, when it is created. If it is lost, revoke it and
create another. Tokens do not expire, so rotate them on a schedule and
revoke any that may have been exposed.

## Endpoints

### `GET /bookings`

Lists bookings, newest first.

**Purpose:** find bookings by status, carrier or date range.

**Parameters:** `status` (optional, one of `draft`, `booked`, `in_transit`,
`delivered`, `cancelled`), `carrier_id` (optional), `from` and `to`
(optional, ISO 8601 dates), `limit` (optional, default 50, maximum 200),
`cursor` (optional, for pagination).

**Returns:** `{"data": [...], "next_cursor": "..."}`. `next_cursor` is
`null` on the last page.

### `POST /bookings`

Creates a booking.

**Purpose:** book a shipment on a lane, for a carrier, with a rate.

**Required parameters:** `origin` and `destination` (objects with
`city` and `country_code`), `pickup_at` (ISO 8601 timestamp),
`equipment_type`, `weight_kg` (integer), and `rate_id` (the id of a
quoted rate).

**Returns:** the created booking, with its `id` beginning `bk_` and a
`status` of `draft`.

### `GET /bookings/{booking_id}`

Retrieves a single booking.

**Purpose:** check the current state of a booking, or fetch its
documents.

**Parameters:** none in the path beyond `booking_id`.

**Returns:** the booking object, including its `status`, `carrier`,
`tracking` and `documents`.

### `POST /bookings/{booking_id}/documents`

Attaches a document to a booking — a rate confirmation, a proof of
delivery, a packing list.

**Purpose:** complete the document set for a booked shipment.

**Required parameters:** `document_type` (one of `rate_confirmation`,
`pod`, `packing_list`, `other`), `filename`, and `content_base64` (the
file, base64-encoded, up to 10 MB).

**Returns:** the document object, with its `id` and `status`.

### `POST /quotes`

Requests a price for a lane.

**Purpose:** get the available carriers and rates for a shipment before
committing to a booking.

**Required parameters:** `origin`, `destination`, `pickup_at`,
`equipment_type` and `weight_kg`.

**Returns:** `{"quotes": [{"rate_id": "...", "carrier_id": "...",
"amount_cents": 41200, "currency": "USD", "transit_days": 2}]}`. Rates
are sorted by amount ascending.

## Errors

Errors are returned with an appropriate HTTP status and a JSON body
of the shape `{"error": {"code": "...", "message": "...", "details": {...}}}`.

| Status | Code | What it means |
| --- | --- | --- |
| `400` | `invalid_request` | The request body failed validation. `details` names the offending fields. |
| `401` | `unauthenticated` | The token is missing, malformed or revoked. |
| `403` | `forbidden` | The token is valid but lacks the scope for this endpoint. |
| `404` | `not_found` | No booking, quote or document with that id exists on your account. |
| `409` | `conflict` | The booking is in a state that does not allow this change, for example attaching a document to a cancelled booking. `details` carries the current status. |
| `422` | `unprocessable` | The request was well-formed but the business rule rejected it, for example a rate that has expired. |
| `429` | `rate_limited` | Too many requests. See the rate limits below. |
| `500` | `internal_error` | Something failed on our side. The request is safe to retry. |

A `409` or a `422` will not be fixed by retrying the same request. Read
the `details` object: it carries the current state and the reason.

## Rate Limits

Requests are limited to **600 per minute per token**, measured as a
sliding window. The limit applies per token, not per account, so adding
a second token doubles the available throughput.

Every response carries the current state of the limit in its headers:

```
X-RateLimit-Limit: 600
X-RateLimit-Remaining: 597
X-RateLimit-Reset: 1712345678
```

When you exceed the limit, the API returns `429` with a
`Retry-After` header giving the number of seconds to wait.

**The consequence of exceeding the limit:** requests that exceed the
limit are rejected with `429` and do not count against the next window.
Rejected requests are not retried for you, so a client that ignores
`Retry-After` will keep getting `429` and will not make progress. Back
off for the number of seconds in `Retry-After` and try again. For
sustained bulk traffic, ask about a higher limit rather than
parallelising around this one — the limit exists to protect the
platform, and a client that works around it affects every other
merchant on it.
