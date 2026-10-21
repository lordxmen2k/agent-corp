# Juniper 3.2

## Summary

Juniper 3.2 is a release about control. Scheduled invoices can now be
paused and resumed without cancelling and recreating them, the tax
rounding rule now matches what the tax authorities actually apply, and
the dashboard is considerably faster on large accounts.

There are two breaking changes, both in the webhook payload and the CSV
export. They are listed below with the one-line change needed to keep
working.

## Breaking Changes

**The `invoice.paid` webhook payload no longer includes the customer
address.** The `customer` object in the payload now carries `id`, `name`
and `email` only. If your handler reads `customer.address`, it will get
`undefined` from version 3.2 onwards. Call `GET /v1/customers/{id}` when
you need the address.

**The CSV export no longer contains the internal row id column.** The
`row_id` column has been removed from every export, including the
invoices, payments and customers exports. If you import by row id, key
on the invoice number or the customer id instead.

## New Features

**Scheduled invoices can be paused and resumed.** An invoice on a
schedule can be paused, which stops the next run from being generated
and leaves the existing one untouched, and resumed, which continues from
where the schedule left off rather than restarting the interval. Paused
schedules are visible in **Invoices → Scheduled**, with a pause control
on each row. A schedule that has been paused for more than six months
is shown as "stale" in the same list, and the first run after a resume
is generated immediately rather than at the next interval boundary.

**Scheduled invoices can be filtered by schedule state.** The scheduled
invoice list accepts a `state` parameter, taking `active`, `paused` or
`all`, so a report can include the paused schedules deliberately rather
than by omission.

**Tax rounding is now half-up.** Previously, tax was rounded half to
even. It is now rounded half away from zero, which is what the tax
authorities in our supported jurisdictions apply. This affects invoices
where a rate produces a half-cent amount. The change is not configurable
in 3.2.

## Fixes

**The dashboard is roughly 40 percent faster on large accounts.** The
previous implementation loaded every invoice in the account before
rendering the first screen. It now loads the current page and a count,
so the first screen appears immediately regardless of how many invoices
the account holds. Filters and the export are unaffected.

**Customer search no longer times out on accounts with more than 50,000
customers.** The search was issuing one query per field. It now issues
one query.

**A draft invoice could be sent twice if the Send button was pressed
twice quickly.** The second press is now ignored, and the invoice
records that it has already been sent.

**Custom fields of type date lost their timezone on export.** Dates are
now exported in the account timezone, as they are shown in the app.

**A refunded payment of zero was not shown in the payments list.** It
now appears, with a zero amount and the refund marker.

## Upgrade Notes

1. **Back up before you upgrade.** 3.2 migrates the invoice table to
   store the tax rounding rule per rate. On a large account this takes
   a few minutes, during which the app is read-only.
2. **Update the `invoice.paid` webhook handler** before you upgrade if
   it reads `customer.address`. The handler will not error — it will
   silently receive `undefined`, which usually surfaces as a blank field
   in a downstream system rather than as a failure.
3. **Update the CSV import** if it keys on `row_id`. Use the invoice
   number instead.
4. **Re-run your reconciliation for the current quarter** if it was
   prepared under the old rounding rule. Invoices already issued are not
   changed, but the quarterly figure may differ by a cent or two.
5. **No configuration changes are required.** The tax rounding change
   applies automatically to all supported jurisdictions, and the
   dashboard change needs nothing from you.
6. **Upgrading from a version earlier than 3.0 is a two-step process.**
   Go to 3.1 first, then to 3.2.
