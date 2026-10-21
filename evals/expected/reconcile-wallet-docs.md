# `reconcile_wallet` API Reference

`reconcile_wallet` reconciles a wallet's confirmed transactions against the balance the ledger expects, and reports the difference in cents. The function is deterministic: the same transactions, the same expected balance, and the same fee rate always produce the same `computed_balance_cents`, `delta_cents`, and `status`. It does not mutate its arguments and performs no I/O.

## Signature

```python
def reconcile_wallet(wallet_id: str, expected_balance_cents: int,
                     transactions: list[dict], fee_bps: int = 50) -> dict:
```

The function takes four arguments and returns a dict. All monetary amounts are integer cents. Fee rates are expressed in basis points: 100 bps = 1%, so the default of 50 bps is 0.5%.

## Parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| `wallet_id` | `str` | — | The wallet being reconciled. Accepted for call-site clarity and correlation. It is not referenced by the returned payload, and neither the fee nor the balance math depends on it. Callers reconciling several wallets in one batch must not rely on `wallet_id` to differentiate results. |
| `expected_balance_cents` | `int` | — | The balance the ledger claims the wallet should hold, in whole cents. Signed values are permitted. This is the comparison target for `delta_cents`. |
| `transactions` | `list[dict]` | — | The wallet's transactions. Each dict must contain `txn_id` (`str`), `amount_cents` (`int`, signed), `status` (`str`: `"confirmed"` or `"pending"`), and `currency` (`str`, three letters). A dict missing any of these keys raises `ValueError`. Any transaction whose `status` is not `"confirmed"` is ignored entirely: no fee, no net, no contribution to the computed balance. |
| `fee_bps` | `int` | `50` | The platform fee in basis points, applied per confirmed transaction before summing, never once on the total. `50` bps = 0.5%. A negative value raises `ValueError`. |

**Fee rule.** The fee is charged on every confirmed transaction regardless of direction, and the fee carries the same sign as `amount_cents`; it is subtracted from the signed amount. An inbound credit of `+10000` cents nets `+9950` cents because the fee is subtracted, not because a magnitude is used. The same rule applies to outbound debits: `-4000` cents takes a fee of `-20` cents and nets `-3980` cents.

**Rounding convention (adopted assumption).** The brief does not specify a rounding rule. This reference adopts floor division toward negative infinity:

```
fee_cents = (amount_cents * fee_bps) // 10000
net_cents = amount_cents - fee_cents
computed_balance_cents = sum(net_cents for confirmed transactions)
```

The fee is computed per transaction, then the nets are summed. The total fee is the sum of the per-row fees, which is not the same number as a fee applied to the summed total, so callers who need the total fee should add up the per-row fees themselves.

## Returns

A dict with exactly four keys.

| Key | Type | Description |
|---|---|---|
| `status` | `str` | `"ok"`, `"mismatch"`, or `"missing_txs"`. |
| `computed_balance_cents` | `int` | The computed balance: the sum of `net_cents` across confirmed transactions only, in cents. |
| `delta_cents` | `int` | `computed_balance_cents - expected_balance_cents`. Zero means the wallet agrees with the ledger. A negative delta means the computed balance is short of the expected balance. |
| `unmatched` | `list[dict]` | The transaction dicts that could not be reconciled. |

**Status precedence (adopted assumption).** The brief names the three statuses but does not fix the rule that selects between them. This reference adopts: `delta_cents == 0` → `"ok"`; `delta_cents < 0` (computed balance short of the expected balance) → `"missing_txs"`; `delta_cents > 0` → `"mismatch"`. This is an assumed rule chosen to disambiguate the brief, not a spec fact.

**`unmatched` is implementation-defined.** The brief does not define how transactions are selected for `unmatched`, and no matching algorithm, heuristic, or population rule is documented here. Treat the contents of this list as left to the implementation.

## Raises

`ValueError` is raised in three cases:

1. `fee_bps` is negative.
2. A transaction dict is missing any required key: `txn_id`, `amount_cents`, `status`, or `currency`.
3. A `currency` value is not exactly three letters.

The currency check is validation-only. The signature has no wallet-side currency field and no currency parameter, so no conversion is performed and no per-currency grouping happens. `currency` is validated for shape only.

## Worked Example

Four confirmed transactions and one pending transaction, reconciled against an expected balance. `fee_bps = 50` (0.5%) is the default.

```python
transactions = [
    {"txn_id": "t1", "amount_cents":  10000, "status": "confirmed", "currency": "USD"},
    {"txn_id": "t2", "amount_cents":  -4000, "status": "confirmed", "currency": "USD"},
    {"txn_id": "t3", "amount_cents": 250000, "status": "confirmed", "currency": "USD"},
    {"txn_id": "t4", "amount_cents":   8001, "status": "confirmed", "currency": "EUR"},
    {"txn_id": "t5", "amount_cents":    500, "status": "pending",   "currency": "USD"},
]

result = reconcile_wallet(
    wallet_id="w-1024",
    expected_balance_cents=262681,
    transactions=transactions,
)
```

Per-transaction fee and net, with `fee_cents = (amount_cents * 50) // 10000`:

| txn_id | amount_cents | status | fee_cents | net_cents |
|---|---|---|---|---|
| t1 | 10000 | confirmed | 50 | 9950 |
| t2 | -4000 | confirmed | -20 | -3980 |
| t3 | 250000 | confirmed | 1250 | 248750 |
| t4 | 8001 | confirmed | 40 | 7961 |
| t5 | 500 | pending | — | — (ignored entirely) |

Worked arithmetic:

- t1: `(10000 * 50) // 10000 = 50`; net `10000 - 50 = 9950`.
- t2: `(-4000 * 50) // 10000 = -20`; net `-4000 - (-20) = -3980`. The fee is `-20` because it carries the sign of `amount_cents`; it is subtracted from the signed amount.
- t3: `(250000 * 50) // 10000 = 1250`; net `250000 - 1250 = 248750`.
- t4: the exact proportional fee is 40.005 cents; the floor convention truncates it to 40 cents (round-half-even would also give 40 here; the conventions diverge at .5 boundaries). Net `8001 - 40 = 7961`.
- t5: pending, so it is ignored entirely — no fee, no net, and no contribution to the sum.

Summed net, which is the computed balance:

```
computed_balance_cents = 9950 + (-3980) + 248750 + 7961 = 262681
delta_cents = computed_balance_cents - expected_balance_cents
             = 262681 - 262681 = 0
```

`delta_cents` is `0`, so the status is `"ok"`. Returned dict:

```python
{
    "status": "ok",
    "computed_balance_cents": 262681,
    "delta_cents": 0,
    "unmatched": [],
}
```

`unmatched` is empty in this example because nothing was left over. The brief does not define how the list is populated, so treat its contents as left to the implementation.

## Edge Cases

### No confirmed transactions

If every transaction is `pending`, or the list is empty, the computed balance is `0` cents, because pending transactions contribute nothing. `delta_cents = 0 - expected_balance_cents`. With a positive expected balance the delta is negative, so under the adopted status precedence the status is `"missing_txs"`. The brief does not describe what `unmatched` contains in this case.

### `fee_bps = 0`

Every fee is `0` cents and every confirmed transaction nets to its full `amount_cents`, so the computed balance is the plain sum of the confirmed amounts. `fee_bps = 0` is valid and does not raise.

### Negative `fee_bps`

Raises `ValueError`. The check applies before any transaction is processed.

### Negative and inbound amounts, and the signed fee

The fee is charged on every confirmed transaction regardless of direction and carries the same sign as `amount_cents`; it is subtracted from the signed amount. At 50 bps, an inbound `+10000` cents nets `+9950` cents, and an outbound `-4000` cents takes a fee of `-20` cents and nets `-3980` cents. A debit does not receive a fee credit, and an inbound credit is not exempt from the fee.

### Rounding-boundary truncation

`fee_cents` is always a whole number of cents, computed with floor division toward negative infinity. For a positive amount the fee is truncated down: `8001` at 50 bps pays `40` cents rather than the proportional `40.005` cents, and `1` cent at 50 bps pays `0` cents. For a negative amount, floor division moves the fee away from zero: `(-4001 * 50) // 10000 = -21`, where truncation toward zero would give `-20`. Under this convention a positive-amount fee is at most 0.5% of the amount, and a negative-amount fee is at least 0.5% of it in magnitude.

### Currency validation

A `currency` value that is not exactly three letters raises `ValueError`. This check is validation-only: the signature has no wallet-side currency field, so there is no conversion and no per-currency grouping. Transactions carrying different currency codes are summed into a single computed balance, as t1–t3 (`"USD"`) and t4 (`"EUR"`) are above.

### Missing transaction keys

A transaction dict missing any of `txn_id`, `amount_cents`, `status`, or `currency` raises `ValueError`, whether the transaction is `confirmed` or `pending`.

### `wallet_id` is accepted but unused in the payload

`wallet_id` is accepted and appears unused in the returned payload. It does not filter, scope, or label the result.
