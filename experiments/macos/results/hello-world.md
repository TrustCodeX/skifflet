# Docker Hub compatibility report · Linux ARM64 on macOS

On 2026-12-27 the [Mac CLI](../README.md) ran the official
[hello-world](https://hub.docker.com/_/hello-world) application in an
isolated Debian 13.8 ARM64 guest. The reviewed image is built from
[scratch with one executable](https://github.com/docker-library/hello-world/tree/0b0efba82b82ace81ab2fb42d25116f9488e6cb4/arm64v8).
The guest ran that executable as `/hello` with no extra arguments.
The Swift host displayed the verified output after normal guest shutdown.

## What was tested

The [opt-in integration test](../test_hub.py) copied the signed CLI to
a new directory with no cached image. It used a minimal environment with
the Docker endpoint set to a nonexistent socket. Both runs used the
same build and separate VM boots.

| Run | Acquisition | Guest observation | Host observation |
| --- | --- | --- | --- |
| 1 | Anonymous pull from Docker Hub | Exit 0 and verified output | Clean shutdown |
| 2 | Verified local objects | Exit 0 and identical output | Clean shutdown |

The launcher used the fixed read-only bundle, UID and GID 65532, a
private network namespace, the AArch64 seccomp policy, no capabilities,
a 64 MiB workload limit and a 32-task ceiling. The driver checked the
waiting init, delegated cgroup, manager handoff and original start
record. It waited for collection and verified the result writer in
`.control` and non-forced runtime deletion. No Docker daemon was invoked
to run the image.

The guest read journal messages for that unit and manager invocation.
It joined nonempty messages with LF in journal order. Both guest and
host checked the normalized output digest. The Docker-specific wording
comes from the image itself. The terminal output does not preserve empty
lines or a trailing newline from the original byte stream.

The test modified the manifest, configuration and compressed layer
individually in a private cache copy. The CLI rejected each variant
before boot. It rejected unreviewed image names, tags and extra arguments.
Offline tests checked archive member types, duplicate entries, paths,
platform, configuration, descriptor mismatch and unexpected messages.
The original five-boot smoke suite, interruption and boot-input checks
passed with the new build.

## Recorded inputs and output

| Object | SHA-256 |
| --- | --- |
| ARM64 v8 OCI manifest | `5099b89d7666cc2186cad769ddc262ddc7c335b33f5fe79f9ffe50a01282b23e` |
| OCI image configuration | `eb84fdc6f2a3a064445bb2a2fbc89c515666c428d6c96b6ab68a4cd218819688` |
| Compressed layer | `58dee6a49ef1c01bb8a00180d70f55b3527c8e7326a05b3c5135c4ff60cfb6d6` |
| Uncompressed layer | `f8975ecc6f0e7f1d7a047a95402220019d4fbf9edd08161c256cf2d4f73009e4` |
| Executable | `aadcf773dad62f26c8fc7f2e4a0298aaca63ec90ec0e2e467191479baa20baec` |
| Normalized journal output | `3824ba559f64bf1d449ab4ba7a0337b1a57b074a199a5253fa8a89b524c585b0` |
| Linux kernel | `e1d28f9ee80d90d3ced63d09ab184607db428608e716b85609dc52b5ae7edef0` |
| Base RAM disk | `9db041c627ea9339e3e4640be4750890b023fa580abadb7b0268fad5d73dcb21` |
| ARM64 Rust launcher | `6032b30736619fa27655ce9948040659e1e975a92d4ca45a4e1b2bef390df1fd` |

The image contains a single static ARM64 binary. The result is limited
to this digest on one Mac. Multi-layer images, shells, networked services,
sustained load and private registry authentication remain untested.
These observations do not measure the cost of running Linux containers.
