# Contributing to Skifflet

The project is reviewing its [architecture decisions](docs/adr/README.md).
Useful contributions include a counterexample, a missing failure case or a
simpler way to meet the same requirements.

Use English for all project material, including documentation, issues, pull
requests, reviews, commits, source code, comments, diagnostics and release
notes.

## Review a proposal

1. Identify the ADR and the claim you want to examine.
2. Describe the host assumptions and the smallest case that supports or
   contradicts the claim. Separate observed results from predictions.
3. Explain how the outcome would affect the decision. Link upstream
   specifications or source revisions when possible.

Keep private infrastructure details, credentials and unsanitized logs out of
public reports. Avoid publishing sensitive security findings in public issues.

## Change a decision

Follow [ADR 0001](docs/adr/0001-record-decisions-first.md). For a new proposal,
copy the [template](docs/adr/template.md), choose the next unused four-digit
number and add the proposal to the index. Check that relative links resolve
from the file containing them and that the index agrees with each status.

Keep design review and implementation in separate pull requests. The
[stage 0](experiments/stage0/README.md), [stage 1](experiments/stage1/README.md),
[stage 2](experiments/stage2/README.md), [stage 3](experiments/stage3/README.md),
[stage 4](experiments/stage4/README.md), [stage 5](experiments/stage5/README.md)
and [stage 6](experiments/stage6/README.md)
instructions cover Rust builds, unprivileged audit tests and privileged
trials on a disposable VM. Keep raw host records private. A passing stage
does not authorize the next one.

For [stage 7](experiments/stage7/README.md), use only synthetic host and
path evidence. Run the offline tests and compare the generated CSV with
the recorded matrix. Keep the fixture inputs, caller assumptions and
expected outcomes reviewable together.

For [stage 8](experiments/stage8/README.md), keep the launcher and
fixture feature flags paired. Run the unprivileged audit tests first.
The timer experiment requires a separate approved Linux guest profile.
Do not publish private invocation records or raw journals.

For [stage 9](experiments/stage9/README.md), run the Rust and Python
checks first. The privileged series uses a private controller socket,
fault injection and a separately approved guest reboot. Publish only the
aggregate matrix and sanitized observations.

For [stage 10](experiments/stage10/README.md), keep the local reader
isolated and the distributed inputs explicitly synthetic. Compare the
stage 7 matrix byte for byte. Publish only aggregate reader counts and
the reviewed build manifest. Keep guest reports and ledgers private.

For [stage 11](experiments/stage11/README.md), keep the forecast separate
from the driver. Preserve unknown answers in the comparison. Keep raw
observations, SSH configuration and temporary identities private. Check
restoration and guest shutdown before publishing the aggregate results.

For the separate [Apple silicon trial](experiments/macos/README.md),
keep the guest isolated and its evidence separate from the amd64 series.
Commit only source, build instructions and sanitized observations.
