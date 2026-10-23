# Northgate Freight API: cutover checklist

Work through these six items in order during the change window, 02:00 to
04:00 UTC. Each item names the owner and the signal that shows the step
worked. If an item's signal does not appear, stop and go back to
`migration-guide.md`, which explains what each step is for.

[ ] Freeze the client's own releases and confirm nobody is deploying - Owner: Customer integrator - Signal: the release pipeline shows no queued deploy for the next two hours
[ ] Change the base URL to https://api.northgate.test/v2 and move the key into the Authorization header - Owner: Customer integrator - Signal: one live shipment request returns HTTP 200 and a body carrying tracking_ref and service_level
[ ] Remove the calls to the three endpoints v2 drops, and rename reference to tracking_ref and priority to service_level in the reader - Owner: Customer backend developer - Signal: a full read of ten recent shipments produces no missing-field errors and no call to the removed endpoints
[ ] Add 429 handling that waits for the Retry-After header - Owner: Customer backend developer - Signal: a deliberate burst is answered with 429 and the client waits and retries instead of writing an empty result
[ ] Run the integration against real traffic and read the logs - Owner: Customer operations lead - Signal: thirty minutes of traffic with no 401, no 404 and no unexpected empty lists, checked by hand against five known shipments
[ ] Confirm the rollback is ready before the window closes - Owner: Customer operations lead - Signal: the v1 base URL and the X-Northgate-Key header are recorded in the runbook and the on-call engineer confirms the switch back in under five minutes
