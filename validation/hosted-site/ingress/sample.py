"""Collect private observations. Map opaque tokens to verified boot IDs offline."""

import concurrent.futures
import json
import re
import ssl
import sys
import threading
import time
from pathlib import Path

from observer import read


class Opaque:
    # Syntax only. Unknown placements MUST fail the private identity join.
    def get(self, key):
        return (
            key if isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key) else None
        )


def collect(host, path):
    context = ssl.create_default_context()
    lock = threading.Lock()
    with (
        path.open("x") as output,
        concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool,
    ):

        def task(i):
            start = time.monotonic()
            wall = time.time()
            result = read(host, Opaque(), context)
            with lock:
                record = dict(
                    seq=i,
                    wall=wall,
                    elapsed=time.time() - wall,
                    start=start,
                    end=time.monotonic(),
                    **result,
                )
                print(json.dumps(record), file=output, flush=True)

        epoch = time.monotonic()
        for i in range(700):
            time.sleep(max(0, epoch + i - time.monotonic()))
            if path.with_suffix(".end").exists():
                break
            pool.submit(task, i)


if __name__ == "__main__":
    collect(sys.argv[1], Path(sys.argv[2]))
