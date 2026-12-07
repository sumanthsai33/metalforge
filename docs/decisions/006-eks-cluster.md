# 006: EKS cluster design

**Status:** accepted (2026-12-07)

**Context:** The controller (Phase 6) and Argo CD (Phase 5) need a Kubernetes cluster. It must look
like production, be explainable line by line, and cost little because it is created and destroyed
each session.

**Options considered**
- Nodes: on-demand `t3.medium` (0.045 USD/h each), Spot (about 0.01-0.02 USD/h), `t3.small`
  (11 pods per node without prefix delegation), Graviton (cheaper, but the CI image is x86 only).
- EKS Auto Mode: less to manage, but a per-instance fee and it hides the node group and add-ons.
- Cluster access: `aws-auth` ConfigMap or EKS access entries.
- Pod AWS access: IRSA (OIDC provider per cluster) or EKS Pod Identity.

**Decision**
- Kubernetes 1.37 (standard support to 2027-12-01). Managed node group, 2 Spot nodes of
  `t3a.medium` or `t3.medium` in private subnets; a variable switches to `ON_DEMAND` for demos.
- Access entries only (`authentication_mode = "API"`); the creator gets no implicit admin, the SSO
  admin role is an explicit entry.
- Pod Identity for pod credentials. IMDSv2 required with hop limit 1, so pods cannot use the node role.
- Secrets encrypted with a KMS key (rotation on). All five control-plane log types, 7 days.
- Public API endpoint limited to one /32 from a git-ignored `terraform.tfvars`; private endpoint on.
- NetworkPolicy enforcement on in the VPC CNI (`enableNetworkPolicy`); the API namespace is
  default-deny, with only the ALB subnets allowed in on port 8000. Images pinned by digest; no CPU
  limits on purpose (throttling), memory limits set.
- Add-ons managed by Terraform at EKS's default version for 1.37; CNI and kube-proxy before nodes,
  CoreDNS after.

**Tradeoff accepted**
- Spot nodes can be reclaimed with 2 minutes' notice; pods reschedule but a demo could stutter.
- The CNI policy sits on the node role (simpler) instead of a Pod Identity role for `aws-node`.
- The public endpoint exists until Phase 10 (Client VPN). A changed home IP blocks `kubectl` until
  `terraform.tfvars` is updated.
- The Load Balancer Controller policy is the upstream one: broad describe rights on `*`.
