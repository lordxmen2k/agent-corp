# NimbusDesk — the API

The app in this package keeps its data in the browser, so it does not need
a server. This document is the API the same application would use if the
data were kept on one: it is the contract the app is written against, and
it is what a future NimbusDesk service would expose.

Every response is JSON. Every request that changes something writes an
entry to the audit log, and every error is an object with an `error` key
and a `message` a human can read.

Base URL: `https://api.nimbusdesk.example/v1`

## The customers

### GET /api/customers

Lists the customers. Archived customers are left out unless `include=archived`
is asked for.

Query parameters:

| name | type | meaning |
|---|---|---|
| `include` | string | `archived` to include the archived customers as well |
| `plan` | string | `Starter`, `Team` or `Scale` to keep only that plan |
| `limit` | integer | the most customers to return, 100 by default |
| `offset` | integer | how many customers to skip, 0 by default |

Response `200`:

```json
{
  "customers": [
    {
      "id": "c1",
      "name": "Harbour Books",
      "email": "accounts@harbourbooks.example",
      "status": "active",
      "created_at": "2026-11-24T09:14:02.000Z"
    }
  ],
  "total": 1
}
```

### POST /api/customers

Adds a customer and opens their subscription.

Request body:

| field | type | required | meaning |
|---|---|---|---|
| `name` | string | yes | the customer's name |
| `email` | string | yes | the customer's email address |
| `plan` | string | yes | `Starter`, `Team` or `Scale` |
| `seats` | integer | no | how many seats, 1 by default |

Response `201`:

```json
{
  "customer": {
    "id": "c2",
    "name": "Harbour Books",
    "email": "accounts@harbourbooks.example",
    "status": "active",
    "created_at": "2026-11-24T09:14:02.000Z"
  },
  "subscription": {
    "id": "s2",
    "customer_id": "c2",
    "plan": "Team",
    "seats": 5,
    "monthly_cents": 14500,
    "started_at": "2026-11-24T09:14:02.000Z"
  }
}
```

`monthly_cents` is the price of one seat times the number of seats: a Team
seat is 2900 cents, a Scale seat is 9900 cents, and a Starter seat is 0.

Errors: `400` when a field is missing or a plan is not one of the three,
`409` when the email address is already on an active customer.

### PATCH /api/customers/{id}

Changes one customer. The fields that may be sent are `name`, `email`,
`plan` and `seats`; sending `plan` or `seats` changes the subscription and
recomputes `monthly_cents`.

Response `200`:

```json
{
  "customer": {
    "id": "c2",
    "name": "Harbour Books Ltd",
    "email": "accounts@harbourbooks.example",
    "status": "active",
    "created_at": "2026-11-24T09:14:02.000Z"
  }
}
```

Errors: `404` when there is no customer with that id, `400` when the body
carries a field that may not be changed.

## The audit log

### GET /api/audit

The audit log, newest first.

Query parameters:

| name | type | meaning |
|---|---|---|
| `customer_id` | string | only the entries about one customer |
| `action` | string | only one kind of entry, for example `customer.archived` |
| `limit` | integer | the most entries to return, 100 by default |

Response `200`:

```json
{
  "entries": [
    {
      "id": "a3",
      "customer_id": "c2",
      "action": "customer.archived",
      "detail": "Harbour Books",
      "at": "2026-11-24T09:16:44.000Z"
    }
  ]
}
```

## The plans

### GET /api/plans

The three plans and what they cost.

Response `200`:

```json
{
  "plans": [
    { "plan": "Starter", "seat_cents": 0, "included_seats": 1 },
    { "plan": "Team", "seat_cents": 2900, "included_seats": 5 },
    { "plan": "Scale", "seat_cents": 9900, "included_seats": 20 }
  ]
}
```
