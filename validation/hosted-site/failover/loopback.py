"""Exercise the real lab binary with synthetic peers. No VM evidence."""

import json
import sys

from exercise import read
from listener import listener, wait_for
from relay import Peer, require
from test_exercise import owner


def check(binary):
    online = set("AB")
    generation = {"A": 1, "B": 1}

    def stream(n):
        def reply(nonce):
            if n not in online:
                raise OSError("channel closed")
            return json.dumps({**owner(n, generation[n]), "nonce": nonce})

        return reply

    peers = {n: Peer(n, owner(n, 1)["run"], stream(n)) for n in "AB"}
    with listener(binary, peers, "e" * 64) as port:
        wait_for(port, ["A", "B"])

        def check_read(n=None):
            code, data = read(port, "/site")
            n = n or data["node"]
            require(
                code == 200
                and data
                == {
                    k: owner(n, generation[n])[k] for k in ("node", "instance", "body")
                },
                "incorrect responder",
            )
            return n

        check_read("A")
        check_read("B")
        online.remove("A")
        check_read("B")
        wait_for(port, ["B"])
        generation["A"] = 2
        online.add("A")
        wait_for(port, ["A", "B"])
        require({check_read(), check_read()} == {"A", "B"}, "readmission")
        online.remove("B")
        check_read("A")
        wait_for(port, ["A"])
        online.clear()
        require(read(port, "/site")[0] == 503, "no owner")
        print("PASS synthetic loopback only")


if __name__ == "__main__":
    check(sys.argv[1])
