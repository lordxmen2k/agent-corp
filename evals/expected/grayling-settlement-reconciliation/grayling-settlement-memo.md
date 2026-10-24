# Grayling Market -- March 2026 settlement reconciliation

Eight settlements cleared in March. This memo reconciles the statement we
were sent (grayling-settlement.csv) against the money we paid out, so that
nothing is paid twice and nothing is missed.

## What the statement says

| Settlement | Merchant | Gross (cents) | Fee (cents) | Net (cents) |
| --- | --- | --- | --- | --- |
| stl-2026-03-0001 | m-4412 | 12000 | 60 | 11940 |
| stl-2026-03-0002 | m-1183 | 18500 | 92 | 18408 |
| stl-2026-03-0003 | m-9076 | 7300 | 36 | 7264 |
| stl-2026-03-0004 | m-2250 | 22100 | 110 | 21990 |
| stl-2026-03-0005 | m-6618 | 5400 | 27 | 5373 |
| stl-2026-03-0006 | m-3304 | 31200 | 156 | 31044 |
| stl-2026-03-0007 | m-7741 | 9800 | 49 | 9751 |
| stl-2026-03-0008 | m-5093 | 41910 | 209 | 41701 |
| **TOTAL** | | **148210** | **739** | **147471** |

Gross for the month is 148210 cents. The platform fee is 50 basis points,
taken on each settlement separately and rounded down to the cent, which is
739 cents across the eight settlements. The net we pay out is 147471 cents.

## How the fee was checked

Every row was recomputed from its own gross: gross times 50, divided by
10000, rounded down. Stl-2026-03-0008 is the row that looks wrong and is
not: 41910 at 50 bps is 209.55, and the statement takes 209. Rounding down
per row is the rule the statement uses, and it is why the fee column does not
add up to the fee on the total. Applying 50 bps once to the gross instead
would give 741 cents, which is 2 cents more than we were charged.

The fee is taken per settlement and never on the total. A row with a gross
of 0 would carry a fee of 0.

## Exceptions

None. Every settlement in the statement has a matching payout, no payout is
missing, and no payout is duplicated.

## What we are asking for

Payment of 147471 cents, being the eight net amounts above, to be released
as a single run on the next settlement day. If the statement changes before
that day, this reconciliation has to be redone: the totals here describe the
statement we were sent, not the market's ledger.
