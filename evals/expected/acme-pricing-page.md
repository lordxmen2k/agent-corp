# Acme Analytics — pricing

## Overview

Acme Analytics charges for product analytics by the number of events you
send, and by the plan you are on. Every plan includes the full
instrumentation library, unlimited dashboards, unlimited team members
and unlimited data retention for the current quarter. You are never
charged for internal users, and you are never charged for the events
your own dashboards send.

The only thing that changes between plans is the monthly event volume
you can send, how long you keep the data, and the support you get when
something goes wrong.

If you exceed your monthly event quota, we do not stop your data and
bill you a surprise. We contact you, we tell you what happened, and you
choose what to do. See the FAQ.

## Starter

**$29 per month.** Up to 1 million events per month.

**Who it is for:** a small team that has just started instrumenting its
product and wants the dashboards to work without a procurement process.

**What it includes:**

- The full tracking library for web, iOS, Android and server-side
  events, with no limit on the number of distinct event types.
- Unlimited dashboards and unlimited team members.
- 3 months of data retention.
- 7-day data exports.
- Email support, answered within one business day.

## Growth

**$99 per month.** Up to 10 million events per month.

**Who it is for:** a product team that has instrumented its core flows
and now needs the data to survive long enough to answer quarterly
questions — retention, activation, the effect of a change shipped three
months ago.

**What it includes, in addition to Starter:**

- 18 months of data retention, so a cohort you started in January can
  still be compared with one you started in July.
- 30-day data exports and scheduled exports to your own storage.
- Funnels, retention curves, and cohort comparison.
- Slack alerts for the metrics you choose to watch.
- Email support answered within four business hours, and a shared Slack
  channel with our support engineers.

## Scale

**$299 per month, billed annually.** Up to 100 million events per month.

**Who it is for:** a company where product analytics is infrastructure
rather than a tool — several teams instrumenting the same product, with
data that has to survive an audit or a board question.

**What it includes, in addition to Growth:**

- Unlimited data retention.
- Warehouse-native exports and a native Snowflake connector, so the
  data can be queried alongside everything else.
- Role-based access control, audit logs, and single sign-on.
- A dedicated support engineer who knows your account, named in a
  quarterly review.
- A 99.9% uptime commitment, with service credits if we miss it.
- Migration help if you are moving from another analytics vendor.

## FAQ

**What happens if we go over our event quota?**
We contact you before your next invoice. You can upgrade to a larger
plan, and the upgrade is prorated to the day, so you pay for what you
use. If you would rather stay on your current plan, we keep ingesting
your events for a 30-day grace period at your existing rate while you
decide. Your data is never dropped and your dashboards keep working
during that period.

**What counts as an event?**
An event is one call to our tracking API with a name and some
properties. Events your own dashboards or our SDKs send internally do
not count against your quota. A single user action that the SDK expands
into several events counts as each of those events, which is why the
quota in the plan is a plan of events and not a plan of users.

**Do you charge for team members?**
No. Every plan includes unlimited users, including unlimited read-only
users. You are charged for the data you send, not for the people looking
at it.

**What happens to our data if we cancel?**
You can export everything for 30 days after cancellation, in a standard
format, from the dashboard or by API. After that window the data is
deleted. We do not keep a copy for our own purposes, and we do not use
your data to train models.

**Is there a discount for annual billing?**
Scale is priced on annual billing, which is why it is quoted that way.
Starter and Growth can be paid monthly or annually; annual billing on
those plans saves two months. The discount is applied to the whole term
and shown on the invoice.

**Can we try it before we pay?**
Yes. The Starter plan includes a 30-day trial with no card required,
and you can move to a paid plan at any point during it. The trial is
the full plan, not a reduced one.
