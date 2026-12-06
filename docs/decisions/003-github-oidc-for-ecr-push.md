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
`repo:sumanthsai33/metalforge:ref:refs/heads/main`. Its policy allows ECR login plus five push
actions on one repository. Sessions last at most one hour.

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
- The role was created and its plan verified, but it is only proven by the first CI run on `main`.
