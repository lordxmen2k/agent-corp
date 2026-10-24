# Tidewater Cycles -- event data dictionary

The extract that ships with this dictionary is tidewater-events.csv: twelve
rows of raw product events, one event per row, captured on 2 March 2026. The
dictionary describes every column in that file, and only those columns.

## Column reference

| Column | Type | Nullable | Example | Meaning |
| --- | --- | --- | --- | --- |
| `event_id` | string | no | `evt-0001` | The id of the event. Unique within the extract and stable across loads. |
| `occurred_at` | string | no | `2026-03-02T08:14:11Z` | When the event happened, in UTC, ISO 8601 with a trailing Z. |
| `user_id` | string | no | `u-1041` | The account the event belongs to. |
| `event_type` | string | no | `page_view` | What happened: page_view, search, booking_started or booking_completed. |
| `value` | integer | no | `3` | The count the event carries: pages seen, results returned, or nights booked. |

## Rules

- The header row is exactly `event_id,occurred_at,user_id,event_type,value`,
  and every row below it has those five columns in that order.
- No column in this file is nullable: a row without all five values is not
  loaded.
- `event_type` only ever holds one of the four values listed above. A new
  event type is a schema change, not a new row.
- `value` is an integer count, never a currency amount and never a
  percentage.
- The extract is one day of traffic. It is a sample, not the full history,
  and it is not a census of the accounts that exist.

## What this file is not

It is not a customer table: there is no email address, no plan and no
billing information here. Joining this file to anything that holds personal
details is a separate job, and it needs its own sign-off.
