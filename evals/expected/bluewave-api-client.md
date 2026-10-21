# BlueWave Python client — reference

A thin, dependency-light wrapper around the BlueWave transactional messaging
API. It handles authentication, request construction, retries on transient
failures, and error translation, so that calling code deals in messages
rather than in status codes.

## Installation

```bash
pip install bluewave-client
```

The client requires Python 3.9 or newer and has no runtime dependencies
beyond the standard library.

## Configuration

The base URL is `https://api.bluewave.test` and authentication is a bearer
token sent in the `Authorization` header. Construct the client once and
reuse it — it keeps the connection pool warm.

```python
from bluewave import BlueWaveClient

client = BlueWaveClient(api_key="bw_live_...", base_url="https://api.bluewave.test")
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `api_key` | required | Bearer token for the API |
| `base_url` | `https://api.bluewave.test` | Root of the API |
| `timeout` | `10` | Per-request timeout in seconds |
| `max_retries` | `3` | Retries for 429 and 5xx responses |

## Usage

```python
import bluewave

from bluewave import BlueWaveClient

client = BlueWaveClient(api_key="bw_live_...")

result = client.send(
    to="+15551234567",
    body="Your order has shipped.",
    sender="BlueWave",
)
print(result["message_id"])
```

A module-level helper is available for one-off sends:

```python
import bluewave
message_id = bluewave.send_sms("+15551234567", "Your code is 481920")
```

## Methods

The client is a single class. The method bodies are shown here in full
so the behaviour is unambiguous.

```python
import json
import time
import urllib.error
import urllib.request

from bluewave import BlueWaveClient, BlueWaveError


class BlueWaveClient:
    """A client for the BlueWave transactional messaging API."""

    BASE_URL = "https://api.bluewave.test"

    def __init__(self, api_key, base_url=None, timeout=10, max_retries=3):
        if not api_key:
            raise ValueError("api_key is required")
        self.api_key = api_key
        self.base_url = (base_url or self.BASE_URL).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries

    def send(self, to, body, sender=None, schedule_at=None):
        """Send a single message and return the API's response object."""
        payload = {"to": to, "body": body}
        if sender is not None:
            payload["sender"] = sender
        if schedule_at is not None:
            payload["schedule_at"] = schedule_at
        return self._request("POST", "/messages", payload)

    def send_bulk(self, messages):
        """Send a list of {'to', 'body'} dicts in one call."""
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages must be a non-empty list")
        return self._request("POST", "/messages/bulk", {"messages": messages})

    def status(self, message_id):
        """Return the delivery status of a previously sent message."""
        return self._request("GET", f"/messages/{message_id}")
```

### `send(to, body, sender=None, schedule_at=None)`

Sends a single message. `to` is the destination number in E.164 form.
`body` is the message text. `sender` is the registered sender id, if the
account has more than one. `schedule_at` is an optional ISO 8601
timestamp for a scheduled send.

Returns a dict with `message_id`, `status` and `accepted_at`.

### `send_bulk(messages)`

Sends a list of `{"to", "body"}` dicts. Returns a list of results in the
same order as the input. The whole batch is rejected if any entry is
malformed, so validate before calling.

### `status(message_id)`

Returns the delivery status of a previously sent message: `queued`,
`delivered`, `failed` or `unknown`.

## Error Handling

All errors raised by this client inherit from `bluewave.BlueWaveError`, so
one `except` clause catches everything this library raises.

| Exception | Raised when |
| --- | --- |
| `BlueWaveError` | Base class for everything below |
| `AuthenticationError` | The API key is missing, wrong or revoked |
| `ValidationError` | The request was rejected as malformed (400) |
| `RateLimitError` | The account exceeded its send rate (429) |
| `ServerError` | The API returned a 5xx after all retries |
| `TimeoutError` | The request did not complete within `timeout` |

A `RateLimitError` carries the `retry_after` value the API returned, so a
caller can back off correctly instead of guessing.

```python
from bluewave import BlueWaveClient, RateLimitError

try:
    client.send(to="+15551234567", body="Your order has shipped.")
except RateLimitError as exc:
    wait = exc.retry_after or 60
    print(f"rate limited, retrying in {wait}s")
```
