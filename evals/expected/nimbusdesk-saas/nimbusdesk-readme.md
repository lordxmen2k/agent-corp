# NimbusDesk

NimbusDesk is a small customer-support desk. It keeps a list of customers,
the subscription each customer is on, and a log of everything that was done
to them. It is the whole product in one page, and it runs in a browser with
nothing installed.

## What is in the package

| file | what it is |
|---|---|
| `nimbusdesk-app.html` | the application: the page, the customer list, the audit log |
| `nimbusdesk-app.css` | the stylesheet |
| `nimbusdesk-app.js` | the behaviour: the customers, the subscriptions, the audit log |
| `nimbusdesk-schema.sql` | the data model a server would use |
| `nimbusdesk-api.md` | the API the app is written against |

## How to run it

Open `nimbusdesk-app.html` in a browser. That is the whole procedure: there
is no build step, no package to install, and no server to start. It works
from a folder on a USB stick and from a file share.

The app talks to nothing. It makes no network requests at all, so it works
offline and nothing about a customer's data leaves the machine.

## The three plans

A customer's subscription is one of three plans, and the monthly figure is
the price of a seat times the number of seats.

| plan | a seat | seats included | a seat a month |
|---|---|---|---|
| Starter | $0 | 1 | $0 |
| Team | $29 | 5 | $29 a seat a month, so $145.00 for five seats |
| Scale | $99 | 20 | $99 a seat a month, so $1,980.00 for twenty seats |

The Starter plan is free and comes with one seat. The Team plan is $29 a
seat a month. The Scale plan is $99 a seat a month.

## What you can do with it

- **Add a customer.** The name, the email address, the plan and the number
  of seats. The monthly figure is worked out for you.
- **Archive a customer.** Archived customers are shown in their own table,
  below the active ones, and keep their subscription history.
- **Restore a customer.** An archived customer can be brought back.
- **Read the audit log.** Every add, every archive and every restore is
  written to the log with the time it happened, newest first.
- **Reset the data.** The button at the bottom clears everything and says
  so in the log.

## Where the data lives

The customers, the subscriptions and the audit log are kept in this
browser's `localStorage`, under the key `nimbusdesk.v1`. That is why a
reload keeps them: nothing is sent anywhere, and nothing is fetched.

The consequence is worth knowing: the data belongs to that browser profile.
Clearing the browser's site data clears the customers, and a different
browser starts empty. The **Reset the data** button does the same thing on
purpose.

`nimbusdesk-schema.sql` is the same three shapes — `customers`,
`subscriptions` and `audit_log` — for a server to hold instead, and
`nimbusdesk-api.md` is the API the app is written against.
