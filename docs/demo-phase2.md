# Phase 2 demo: CI pipeline, image scanning, push to ECR with OIDC

Evidence captured 2026-12-06 from GitHub Actions and read-only AWS CLI calls. All data is invented.

## Pipeline run (commit `64bae50`)

Workflow: [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). Triggered by a push to `main`.

| Job | Result | Time |
|---|---|---|
| `lint and test` (ruff, pytest) | passed | 13 s |
| `build and scan` (build, Trivy, Checkov) | passed | 1 m |
| `push to ECR` (OIDC, build, push) | passed | 25 s |

`lint and test` and `build and scan` run in parallel; `push` waits for both. End to end that is about
1 m 25 s plus runner startup. A pull request runs the same checks but never the push job.

No AWS access key exists in GitHub or in the repo. The push job exchanges a short-lived GitHub OIDC
token for temporary credentials ([decision 003](decisions/003-github-oidc-for-ecr-push.md)).

## Image in ECR

```console
$ aws ecr describe-images --repository-name metalforge-ecr-api
tags: 64bae509b676605b46146b53046abde0e6a3e32f   pushed 2026-12-06T11:24:57Z   55,242,972 bytes
```

The tag is the commit SHA, and the repository has immutable tags, so a tag can never be overwritten.
Two commits that change no image content give the same digest with two tags (seen for the first push).

## Vulnerability numbers

| Scanner | What it counts | Before hardening | After |
|---|---|---|---|
| Trivy in CI (HIGH, CRITICAL, fix available) | findings we can act on | 12 | **0** |
| ECR scan on push (HIGH) | all findings, fixed or not | 13 | **4** |

What the 4 remaining ECR findings are: `util-linux` 2.41.5-0+deb13u1 (CVE-2026-76642, -78408, -78409,
-78410). Debian has not shipped a fix, so Trivy ignores them and the build stays green. They are
accepted risk until a fixed package appears; the build turns red on its own when one does
([decision 004](decisions/004-scanner-policy-and-image-hardening.md)).

How the 12 were cleared: pip removed from both stages (5 Python findings in vendored libraries) and a
targeted `apt-get install --only-upgrade` of `openssl`, `libssl3t64`, `openssl-provider-legacy` and
`libzstd1` (7 Debian findings). Image size 223 MB to 226 MB; time to healthy unchanged (about 1.8 s).

## Failures met on the way (and fixes)

| Symptom | Cause | Fix |
|---|---|---|
| Checkov `invalid choice: 'dockerfile,terraform'` | the action rejects comma lists | `framework: all`, later replaced by pip |
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | GitHub's `sub` claim now carries numeric owner and repo IDs | trust policy uses `owner@id/repo@id` |
| `ecr:BatchGetImage` denied on push | BuildKit reads the image after upload; policy was incomplete | added to the role policy |
| Checkov `CKV_AWS_19` and `CKV_AWS_21` failed | checkov-action bundles Checkov 2.0.930, which does not link separate S3 versioning and encryption resources | `pip install checkov==3.4.14`; no false skips |

## Failure modes

| Component | If it breaks | Recovery |
|---|---|---|
| Trivy or Checkov finds a problem | build goes red, `push` is skipped, nothing reaches ECR | fix the finding or add a reasoned `checkov:skip` |
| New fixed HIGH CVE in the base image | same red build, even for unrelated commits | update the `apt` upgrade line or bump the base image |
| OIDC trust policy mismatch | `push` fails at "Assume AWS role"; no image is pushed | compare the token claims with the trust policy |
| ECR push interrupted | immutable tag stays free; re-run the job | `main` runs are never cancelled, to avoid half uploads |
| Checkov version drift | pinned by hand, so it never changes silently | bump the version in `ci.yml` and re-run locally first |
