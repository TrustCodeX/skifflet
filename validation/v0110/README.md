# Private application networking · Linux 0.11.0-dev.1

Two public OCI applications can share a private network on one Linux
amd64 guest. Ordinary runs remain offline. The [trial](trial.py) connects
an HTTP API to an in-memory SQLite calculation and exercises failure and
recovery. Read the [observations and limits](RESULTS.md) before reproducing it.

```text
guest 127.0.0.1:18080  ->  api:8080  ->  sales:7070
                           Node.js       Python + SQLite
                           |             |
                           + private DNS +
```

## Run a private service

Use the matching CLI, engine, approved image digests and [policy](hub.json).
After the pull phase, start the controller with SKIFFLET_OFFLINE=1 and
the guest restrictions below. Confirm that `skifflet info` advertises
`private-network` and `loopback-tcp`. The CLI accepts network options
before the image. The explicit request form returns a durable invocation
ID for use with `skifflet inspect`, `logs`, `stop`, `wait` and `rm`.

```sh
python_image=python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391
node_image=node@sha256:b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975

skifflet run --network private --name sales --memory 96m \
  "$python_image" --request sales-demo -- python3 -c \
  "import http.server as h;H=h.BaseHTTPRequestHandler;H.do_GET=lambda s:(s.send_response(200),s.end_headers(),s.wfile.write(b'100'));h.HTTPServer(('',7070),H).serve_forever()"

skifflet run --network private --name api --memory 192m \
  -p 127.0.0.1:18080:8080 "$node_image" --request api-demo -- node -e \
  "let h=require('http');h.createServer((q,s)=>h.get('http://sales:7070/',r=>r.pipe(s)).on('error',e=>s.end(e.code))).listen(8080,'0.0.0.0')"

curl --noproxy '*' http://127.0.0.1:18080/invoice
```

This short example uses a constant response. Wait for the services to
start before querying. The automated trial computes the value in SQLite
and supplies explicit SIGTERM handlers. Use a separate fresh deployment
for the trial. To retire a manual invocation, stop it with a fresh
request key, wait for completion, then remove it with a different key.

```sh
skifflet stop "$id" --request "stop-$id"
skifflet wait "$id"
skifflet rm "$id" --request "rm-$id"
```

## Contract

- Both policy flags default to false. Set `allow_private_network` to
  enable named peers and `allow_loopback_publish` to also permit the
  guest binding. The latter requires the former. Terminal sessions
  cannot join this network.
- One network called `private` supports two concurrent jobs, one per
  image digest. Each name starts with a lowercase ASCII letter, contains
  up to 63 lowercase letters, digits or hyphens and ends in a letter or
  digit. The name `localhost` is reserved. Changes to names or bindings
  conflict under an existing request key.
- The resolver at 10.42.0.1 answers single-label UDP A queries from
  registered peers with zero TTL. It never forwards queries. Each
  bundle needs a real /etc directory without an existing resolv.conf.
  The engine creates and verifies a read-only file in the private copy.
- `-p` and `--publish` accept only `127.0.0.1:18080:PORT` with a decimal
  target from 1024 to 65535. The relay handles one TCP connection at a
  time with a three-second forwarding deadline and 64 KiB combined
  transfer budget. The published address belongs to the guest.
- Inspection reports the network generation, alias, current address,
  attachment, requested mapping and active binding. Probe the service
  separately to establish readiness. Controller loss closes publication.
  Start a fresh invocation after reconciliation to restore service.

## Reproduce the guest checks

Follow the [application trial prerequisites](../v0100/README.md#reproduce-the-automated-trial)
using this revision and a fresh skifflet-v0110 deployment. Install the
matching binaries, importer, images.json, hub.json, trial.py and the guest
harness below. Keep the deployment root-owned. The controller needs the
private subnet and guest loopback during the application phase.

```sh
sed 's/skifflet-v080/skifflet-v0110/g;s/MemoryMax=192M/MemoryMax=2G/g;s|else "IPAddressDeny=any",|else "IPAddressDeny=any", *([] if online else ["IPAddressAllow=127.0.0.1/32 10.42.0.0/24"]),|' \
  validation/v080/trial.py > guest.py
```

1. Check the two platform manifests independently and ensure the guest
   has no active Skifflet units or workload UIDs. Reserve port 18080 for
   the test and leave it free.
2. Apply the [temporary registry restrictions](../v080/README.md#reproduce-the-trial)
   only to the unprivileged importer with a maximum 120-second expiry.
   Run `sudo python3 -IBu /opt/skifflet-v0110/trial.py pull`.
3. Remove the temporary registry rules even on failure. Verify the
   original firewall digest before starting applications.
4. Run `sudo python3 -IBu /opt/skifflet-v0110/trial.py run`. This
   deliberately interrupts the trial controller. It requires a clean
   ledger before starting and retires the two images after success.
   Inspect private evidence before retrying a failed run.
