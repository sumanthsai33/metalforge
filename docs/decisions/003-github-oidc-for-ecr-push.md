# 003: GitHub OIDC for pushing images to ECR

**Status:** accepted (2026-12-06)

**Context:** CI must push the API image to ECR. Something has to prove to AWS that the workflow
is allowed to. The project rule is no static AWS access keys.

**Options**
1. IAM user with an access key stored as a GitHub secret: simple, but the key never expires,
   must be rotated by hand, and a leak gives access until someone notices.
2. OIDC: GitHub issues a short-lived signed token per run, and AWS exchanges it for temporary
   credentials. Nothing secret is stored anywhere.

**Decision:** option 2. The role `metalforge-iam-github-ecr-push` trusts GitHub's OIDC provider only
when the token's audience is `sts.amazonaws.com` and its subject is exactly
`repo:sumanthsai33@96521315/metalforge@1483679759:ref:refs/heads/main`. Its policy allows ECR login
plus six push actions on one repository. Sessions last at most one hour.

**Two things the first CI runs taught us**
- The `sub` claim includes the permanent numeric IDs of the owner and the repo
  (`owner@id/repo@id`), not just the names. My first policy used names only and AWS denied the
  token. The IDs survive renames, so a recreated repo with the same name cannot assume the role.
  Found by printing the token's non-secret claims in a temporary debug step.
- BuildKit calls `ecr:BatchGetImage` while pushing a manifest, so a policy of only the five
  "write" actions fails after the layers upload. Added, scoped to the one repository: the role can
  now read manifests there, but still cannot download layers or delete images.

**Related choices in the same layer**
- Image tags are immutable, so a tag always means one build. CI tags images with the commit SHA.
- ECR keeps the newest 10 images, so storage cost stays flat.

**Tradeoff accepted:**
- Only `main` can push, so the push step cannot be tested from a feature branch without
  loosening the `sub` condition.
- Renaming or moving the GitHub repository breaks the trust condition until the variables change.
- Immutable tags mean a failed push of a given SHA cannot be retried with the same tag if the
  first attempt partly succeeded.
- `ecr:GetAuthorizationToken` must use `Resource: "*"`; AWS does not allow scoping it.
- The owner and repo IDs are pinned as variables. Transferring or recreating the repo changes the
  IDs and breaks the push until they are updated, which is the intended protection.
- Proven end to end on 2026-12-06: the CI run on `main` assumed the role and pushed an image to ECR
  tagged with its commit SHA. ECR was checked afterwards with `describe-images`.
