# Atlas — connecting your CRM

Atlas is a field-service scheduling tool. This guide is for the
operations lead who has to connect Atlas to a CRM for the first time.

The connection takes about twenty minutes if you have the two pieces of
information listed under Prerequisites. You do not need engineering help
for the standard setup; if you need a custom field mapping, ask before
you start, because that part does need someone to write code.

## Prerequisites

You need these before you start. If you do not have all four, the setup
will stop part-way and you will have to undo it.

1. **An Atlas admin account** with permission to manage integrations.
   A dispatcher account is not enough.
2. **A CRM account with API access.** You need an API key or service
   account, and the key must be able to read contacts and write
   appointments. Read-only keys will pass the first check in setup and
   fail later, when the first booking is written back.
3. **The CRM's base URL**, and confirmation of which region your account
   is in. Connecting a US account to an EU endpoint fails in a way that
   looks like an authentication problem.
4. **A decision about what syncs.** The two that matter: do bookings
   sync to the CRM, and do CRM contacts create Atlas jobs? Both default
   to off, and both are set in step 3.

## Setup

Work through the steps in order. Atlas refuses to move to the next step
until the current one verifies, so you will not end up half-configured.

1. **Open the integration settings.** Go to **Settings → Integrations →
   Add CRM**. The connection form opens with the provider list. Select
   your CRM and enter its base URL and API key.

   *You will see:* the provider row marked **Connected** with a green
   check, and the key shown as a masked value ending in the last four
   characters. If the row stays amber, the base URL is wrong — check
   the region before checking the key.

2. **Grant the scopes.** Atlas asks for permission to read contacts and
   to read and write appointments. Approve them in your CRM's consent
   screen.

   *You will see:* the permissions step marked **Approved**, and a
   consent record in your CRM's audit log. If your CRM shows the
   request as pending, the consent screen needs a second approver and
   the setup cannot continue until they accept.

3. **Choose what syncs.** Decide, for bookings and for contacts, whether
   they sync to the CRM, to Atlas, or both. The default for both is off,
   so nothing moves until you turn it on deliberately.

   *You will see:* the two toggles showing their current state, and a
   line under the form reading **No records will sync until you enable
   at least one direction.** That line disappearing is your signal that
   at least one direction is on.

4. **Map the fields.** Atlas maps a small set of fields automatically.
   You can leave the automatic mapping alone for a first connection, or
   map contact fields such as email, phone and address to your CRM's
   equivalents.

   *You will see:* each Atlas field marked **Automatic** or **Mapped**,
   with the CRM field it points at shown next to it.

5. **Run the first sync.** Press **Sync now**. The first sync imports
   the last 30 days of activity from your CRM.

   *You will see:* a progress line, then **Sync complete — 0 records
   imported** or a count. Zero imported is a success, not a failure: it
   means there was nothing in the last 30 days that matched, and it is
   the normal result on a new account. The number that matters is that
   the run finished rather than errored.

## Verification

Confirm the connection works before you tell anyone it does. All three
checks take a minute.

1. **Open a test booking** in Atlas, and check that it appears in your
   CRM within a minute. If bookings are set to sync to the CRM, this
   is the check that matters most.
2. **Check the sync log** under **Settings → Integrations → Sync
   history**. The most recent run should be marked **Succeeded**, with a
   finish time. A run marked **Partially failed** means some records
   were rejected — expand it and the rejected records list the reason.
3. **Send yourself a test booking** by creating a contact in your CRM
   and waiting for it to arrive in Atlas. This exercises the other
   direction.

## Troubleshooting

**Setup stops at step 1 and the provider row stays amber.**
The base URL is usually the cause, and the region is the usual reason the
base URL is wrong. Check that the URL you entered is the base for your
account's region and that it includes the version segment. Then check
that the API key has not been revoked in the CRM — a revoked key
produces the same amber row.

**Step 2 stays on "waiting for approval".**
Your CRM requires a second approver for the consent request. Find the
pending request in your CRM's admin area and have it approved, then
reload the Atlas setup page. Nothing needs to be re-entered.

**The first sync completes but imports nothing.**
This is usually correct behaviour rather than a fault. The first sync
only looks at the last 30 days, and it only imports records that match
the mapping in step 4. If your CRM's contacts have no email address,
they will not match, because email is the key Atlas matches on. Check
one contact in the CRM against the mapping table and confirm the field
that should carry the email is actually populated.

**Records appear in the CRM but without their bookings.**
The contact direction is on and the booking direction is off, or the
booking direction is on and the booking creation step failed silently
for those records. Open the sync history and check whether the bookings
were sent at all. If they were sent and rejected, the rejection reason
names the field that was refused.

**Bookings sync to the CRM but the times are wrong.**
The timezone on your Atlas account and the timezone on your CRM account
are different, and the booking times are being written as UTC. Set the
timezone on the Atlas account to match the CRM's, in **Settings →
Organisation**, and re-sync the affected bookings.

## Rollback

Disconnecting is reversible and takes a moment.

1. Go to **Settings → Integrations**, find the CRM connection, and
   choose **Disconnect**. Atlas stops syncing immediately. Records
   already written to either system are not touched.
2. **Revoke the consent** in your CRM's admin area, and delete the API
   key you gave Atlas. Revoking the consent is the important half:
   disconnecting in Atlas stops Atlas from using the key, but it does
   not take the key back from the CRM's own records.
3. **Decide what happens to the records.** Atlas does not delete
   contacts or bookings it created while the connection was live, and
   it does not delete the bookings it wrote to the CRM. They remain in
   both systems. If you need them removed, delete them from the CRM
   first, then from Atlas — in that order, so a re-sync cannot recreate
   what you just removed.
4. **Note the date and the reason** in the integration log. A
   disconnected integration that is not recorded is one somebody will
   reconnect by accident in six months.
