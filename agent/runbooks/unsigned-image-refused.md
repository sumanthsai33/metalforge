---
title: A pod was refused because its image is not signed
alerts: []
---

Kyverno only admits images signed by this repository's CI on `main`. A pod whose image is
unsigned, signed by something else, or pulled from another registry is refused with
`the image is not signed by the CI workflow of this repository`. This is working as designed.

## Check (read only)
- The refusal message on the ReplicaSet or Job, and the image reference it names.
- Whether the image is pinned by digest, and whether that digest came from a CI run on `main`
  that finished its signing step.
- The CI run: a failed signing step (for example a Sigstore outage) leaves an unsigned image in ECR.

## Usual causes
- A tag or digest in `kustomization.yaml` that CI never signed.
- A CI signing step that failed, so the newest image is unsigned.

## Proposed fix (needs a human)
Pin a digest from a CI run whose signing step succeeded, in Git. Do not weaken the policy.
