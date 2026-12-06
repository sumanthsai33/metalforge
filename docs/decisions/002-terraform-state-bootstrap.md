# 002: Terraform state bootstrap and locking

**Status:** accepted (2026-12-06)

**Context:** Terraform state must live in S3 with locking, never on a laptop. But the bucket must
exist before Terraform can store state in it, and we want that bucket defined in code too.

**Options: creating the bucket**
1. Create it with a CLI script, then point Terraform at it: never any local state, but the bucket's
   settings (versioning, encryption, policy) live outside Terraform and cannot show drift.
2. Terraform creates it with temporary local state, then `init -migrate-state` moves the state
   into the bucket: everything is in code, but state is local for a few minutes.

**Options: locking**
1. DynamoDB lock table: the long-standing approach, but one more resource to create and pay for.
2. Native S3 locking (`use_lockfile = true`, Terraform 1.10+): no extra resource.

**Decision:** option 2 for creation, native S3 locking. The bootstrap layer
(`infra/terraform/bootstrap/`) created the bucket, then its own state was migrated into it at
`bootstrap/terraform.tfstate`. The local state files were deleted and are gitignored.

**Tradeoff accepted:**
- State was local for about a minute, briefly breaking "never local state". The file was gitignored
  and its size matched the S3 copy before deletion.
- `prevent_destroy` protects the bucket, so tearing the project down needs a deliberate edit.
- Backend blocks cannot use variables, so the bucket name and account ID are literal in `backend.tf`.
- Encryption is SSE-S3 (AES256), not a customer KMS key: no key to manage or pay for, but no
  key-level audit trail. Access logging is also off. Both are acceptable for dev state and will be
  recorded as explicit Checkov skips.
- The S3 lock was exercised by a normal plan, but a deliberate two-writer collision was not tested.
