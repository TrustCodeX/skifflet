# Skifflet website

The [project site](https://skifflet.com/) covers the Linux developer preview
through 0.38.0-dev.1 and the separate Gateway 0.39 development preview.
The failover chart shows the serving guest for each request in the
[completed repeat](../validation/hosted-site/failover/REPORT.md).
The first run failed and is reported separately. Run the playback test
against the archived measurements when updating the sequence.

The interactive Compose diagram describes the 0.21
shop trial with each engine’s native CLI. The Stage 5 measurements refer
to the earlier Python controller. The catalog and impact simulations
use fictional data. The site makes no calls to a runtime, catalog or
telemetry service.

## Preview checks

Select each service in the shop diagram and check its result against
the linked trial. Expand the differences table and the Docker image and project
examples. Verify that the Linux source build and packaged alpha link to
their respective instructions. Keep trial links pinned to the reviewed
revision when updating the page.

## Stage 5 benchmark

Open [the local benchmark](http://127.0.0.1:8080/#benchmark) after starting
the preview below. Compare the idle engines or select 1, 10 or 100 sleeping
containers. Expand the table to inspect the five paired rounds. Each bar
shows an engine median. The percentage is the median of the five individual
reductions relative to Docker. The two controller recovery checks cover
different operations, so the site reports elapsed times without ranking them.

The page fetches [stage5.csv](public/stage5.csv) from the same origin.
This is a copy of the Stage 5 export `experiments/stage5/results/windows.csv`.
Its 40 rows exclude ten clean windows. Each row already includes the memory
difference from that boot's clean window. The static 100-container result
remains readable without JavaScript or if the data cannot load.

When refreshing the data, verify the source export, update the static
comparison and methodology in `public/index.html` and check the expected
values against the new report. Run the dependency-free tests with Node.js 24.

```sh
node --test website/*.test.mjs
```

## Explore the examples

- The [service catalog](https://skifflet.com/#catalog) illustrates ADR 0008.
  Compare a planned drain, failed checks and expired host reports from A.
- The [impact simulation](https://skifflet.com/#impact) illustrates
  [ADR 0009](https://github.com/TrustCodeX/skifflet/blob/5abfabedc9003f25f68d6eebb416e418fd95f97e/docs/adr/0009-consumer-reachability-and-impact.md#worked-example).
  Pick a proposed drain, select a checkout caller and compare its routes
  before and after the change. Change the evidence for E to see how a
  successful call or an explicit denial changes the prediction.

The examples are independent. Reset the impact simulation to reproduce the
worked example. Draining B leaves A with C, blocks D and leaves E uncertain.
With B already draining, taking C out of service blocks A while D was
already blocked. The control changes only the illustration.

## Preview

From the repository root, run the following command and visit
[the local preview](http://127.0.0.1:8080/).

```sh
python3 -m http.server 8080 --bind 127.0.0.1 --directory website/public
```

The static site has no build step. To test the origin configuration with
an unprivileged nginx process, use the same URL after stopping the preview.

```sh
docker run --rm --read-only --tmpfs /tmp --cap-drop ALL --user 101:101 \
  --security-opt no-new-privileges -p 127.0.0.1:8080:8080 \
  -v "$PWD/website:/srv/skifflet/current:ro" --entrypoint nginx \
  nginx:stable-alpine -c /srv/skifflet/current/nginx.conf -g 'daemon off;'
```

Only `public/` is served. The origin expects HTTPS termination by a trusted
reverse proxy that sets `X-Forwarded-Proto`. Requests for `www.skifflet.com`
redirect to the canonical domain.

## Assets

The illustrations are original SVGs. The locally served Latin variable subset
of [Manrope](https://fontsource.org/fonts/manrope) comes from
`@fontsource-variable/manrope@6.0.0` and retains its
[SIL Open Font License](public/fonts/LICENSE.txt).
