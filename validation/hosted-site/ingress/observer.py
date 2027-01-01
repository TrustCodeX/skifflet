"""Direct HTTPS observations. One fresh connection and challenge per read."""

import http.client
import secrets
import ssl
import time


def read(host, placements, context=None):
    start = time.monotonic()
    nonce = secrets.token_hex(16)
    conn = http.client.HTTPSConnection(
        host, timeout=4, context=context or ssl.create_default_context()
    )
    status = 0
    outcome = "transport"
    node = None
    try:
        conn.request(
            "GET",
            "/" + nonce,
            headers={"Cache-Control": "no-cache", "Connection": "close"},
        )
        response = conn.getresponse()
        status = response.status
        body = response.read(512)
        if status != 200:
            outcome = "http"
        elif response.getheader("X-Site-Challenge") != nonce:
            outcome = "challenge"
        elif body != b"a-static":
            outcome = "body"
        elif "no-store" not in response.getheader(
            "Cache-Control", ""
        ).lower() or response.getheader("CF-Cache-Status", "").upper() in (
            "HIT",
            "STALE",
            "UPDATING",
        ):
            outcome = "cache"
        else:
            node = placements.get(response.getheader("X-Site-Placement"))
            outcome = "ok" if node else "owner"
    except ssl.SSLError:
        outcome = "tls"
    except TimeoutError:
        outcome = "timeout"
    except (OSError, http.client.HTTPException):
        outcome = "transport"
    finally:
        conn.close()
    return {
        "status": status,
        "result": outcome,
        "owner": node,
        "latency": time.monotonic() - start,
    }
