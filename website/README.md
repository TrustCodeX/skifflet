# Skifflet website

The [project site](https://skifflet.com/) explains the proposed design. The
catalog scenarios use fictional data in the browser. They make no calls to a
runtime, catalog or telemetry service.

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
