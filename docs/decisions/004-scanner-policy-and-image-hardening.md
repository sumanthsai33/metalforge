# 004: Scanner policy and image hardening

**Status:** accepted (2026-12-06)

**Context:** The first green pipeline run pushed an image with 12 HIGH findings that all had fixes:
5 in libraries bundled inside pip (`msgpack`, `urllib3`, `setuptools`) and 7 in Debian packages
(`openssl`, `libssl3t64`, `openssl-provider-legacy`, `libzstd1`). The app and its 16 dependencies had
none. The newest `python:3.14-slim` still shipped `openssl` 3.5.9, so rebuilding did not help.

**Options for the Debian findings**
1. `apt-get install --only-upgrade` of the four packages: fixed today, but builds are not fully
   reproducible until the base image catches up, and the image gains a layer.
2. Wait for a patched base image and record a dated exception: simpler Dockerfile, but a pushed
   image carries known fixed HIGH findings meanwhile.

**Decision:**
- Option 1, with a comment in the Dockerfile saying when to delete the line.
- Remove pip from both stages: nothing needs a package manager at runtime. This cleared all 5
  Python findings.
- Trivy and Checkov both block the build. Trivy fails on HIGH or CRITICAL findings that already have
  a fix (`ignore-unfixed`), because an unfixed finding is not something the team can act on.
- Five Checkov findings are skipped in code, each with a reason beside the resource: KMS keys for the
  state bucket and ECR repository (about 1 USD a month each, not worth it for dev), and access
  logging, cross-region replication and event notifications on the state bucket (no consumer, and
  versioning already covers recovery).

**Result:** Trivy HIGH+CRITICAL fixed findings 12 to 0, measured on the exact image CI pushed and
then on the rebuilt image. Checkov: 0 failed, 5 skipped with reasons.

**Tradeoff accepted:**
- Image grew from 223 MB to 226 MB: the upgrade layer still contains the old package files below it.
- A new fixed HIGH CVE in the base image turns the build red until the Dockerfile is updated. That
  is the intent, but it can block unrelated work.
- Local checks used the latest Checkov and Trivy images; the CI actions pin their own versions, so
  results can differ slightly.
- Skipped checks are accepted risk, not fixed risk. Revisit them when the project holds anything
  other than invented dev data.
