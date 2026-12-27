# Skifflet website

The [project site](https://skifflet.com/) explains the proposed design. Both
examples use fictional data in the browser. They make no calls to a runtime,
catalog or telemetry service.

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
