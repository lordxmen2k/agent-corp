# Pinegrove Payments -- checkout incident runbook

This runbook is for the on-call engineer when the checkout service stops
completing payments. It covers one incident class: checkout requests that
are accepted and then never settle. Everything else -- a total outage, a
payment provider outage, a card scheme incident -- goes to the escalation
contact, and this runbook says so rather than pretending to cover it.

## Symptoms

- Checkout requests return 200 with a payment id, and the payment never
  reaches a settled state.
- The payments dashboard shows a growing band of payments in `authorised`
  with no capture, oldest first.
- Customers write in saying they paid and nothing arrived.
- The error rate on `POST /v1/checkout` is normal. That is the trap: the
  symptom is not in the request rate, it is in the settlement rate.

## Triage

Before touching anything, establish that it is this incident and not the
next one:

1. Check the settlement lag on the dashboard. If the oldest unsettled
   payment is under ten minutes old, there is nothing to do: settlement
   normally takes up to five.
2. Check the provider status page. If the provider is degraded, stop here
   and escalate; nothing in this runbook fixes their outage.
3. Check the deploy log for the last four hours. If a release went out in
   that window, the likely cause is that release and the fastest path is
   the rollback at the end of this runbook.
4. Confirm the payment queue depth. A growing queue with no deploy in the
   window points at the worker, not at the code that fills the queue.

Record the time you started triage. Every step below is timed against it.

## Procedure

1. **Freeze the queue.** Pause the settlement worker so the backlog stops
   growing. Do not skip this step: every minute of delay is a minute of
   duplicate capture risk later.

   **Verify:** the dashboard's queue depth stops climbing within two
   minutes, and the worker shows as paused in the ops console.

2. **Find the stuck payments.** List the payments in `authorised` with no
   capture attempt, newest first. The first one on the list is the payment
   you will work through; the rest are waiting behind it.

   **Verify:** the list returns payments, not an empty page, and the oldest
   one on it matches the oldest payment on the dashboard.

3. **Read the worker log for the first stuck payment.** You are looking for
   the reason it stopped: a timeout from the provider, a rejected capture,
   or a parse error on the provider's response. Write the reason down
   before you change anything.

   **Verify:** the log shows a line for that payment id with an error, and
   the reason you have written down names one of the three.

4. **Repair the stuck payment.** If the reason is a timeout, re-run the
   capture for that payment only. If the reason is a rejected capture, do
   not re-run it: send it to the escalation contact, because a rejected
   capture usually means the customer's card needs a fresh authorisation,
   which is a conversation with the customer, not a job to retry. Repair
   one payment, then go back to step 2 for the next one.

   **Verify:** the payment you repaired leaves `authorised` and appears as
   `settled`, and the customer receives the confirmation email.

5. **Restart the worker and drain the queue.** Resume the settlement worker
   and watch the queue depth fall. Leave the worker running: the incident
   is not over until the backlog is empty and the lag is back to normal.

   **Verify:** the queue depth reaches zero, the oldest unsettled payment
   is under five minutes old, and the settlement success rate is back to
   its normal range over a full ten-minute window.

## Rollback

If step 3 shows that the cause is a release rather than the provider, roll
the service back to the last good version:

- Deploy the previous version from the release pipeline, using the same
  pipeline, not a hotfix on the box.
- The settlement worker stays paused until the rollback has finished and
  the service has reported healthy for five minutes.
- Then resume the worker and work through the backlog from step 2 of the
  procedure.
- If the rollback does not clear the backlog within thirty minutes, stop
  and escalate. Do not roll forward and do not roll back a second time.

A rollback does not undo a capture that has already been sent to the
provider. Anything that was sent is reconciled by the provider's own
records, and the payments team needs to be told which ids went out during
the incident window.

## Escalation

Escalate to the payments lead, and then to the duty manager, if any of the
following is true:

- The provider status page shows a degraded provider.
- The oldest unsettled payment is more than two hours old.
- A capture was rejected for a reason that is not a timeout.
- The rollback did not clear the backlog within thirty minutes.
- Any payment is more than one day old and still unsettled.

Write the escalation note while you are still in the incident: the time
triage started, the reason found in step 3, the ids of the payments that
were repaired or escalated, and the deploy that was rolled back if there
was one. The customer support team needs the list of affected payment ids
before they answer the first ticket, and the payments team needs the
reconciliation list at the end of the day.
