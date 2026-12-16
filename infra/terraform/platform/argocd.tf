# Argo CD as an EKS capability: AWS runs it outside the cluster, and people sign in to it with IAM
# Identity Center. Billed per hour (about 0.03 USD) plus a little per Application.

data "aws_ssoadmin_instances" "main" {
  provider = aws.identity
}

data "aws_identitystore_user" "admin" {
  provider          = aws.identity
  identity_store_id = tolist(data.aws_ssoadmin_instances.main.identity_store_ids)[0]

  alternate_identifier {
    unique_attribute {
      attribute_path  = "UserName"
      attribute_value = var.argocd_admin_user
    }
  }
}

data "aws_iam_policy_document" "argocd_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["capabilities.eks.amazonaws.com"]
    }
  }
}

# The repository is public, so the role needs no AWS permissions; what it may do in the cluster
# comes from the access policy below.
resource "aws_iam_role" "argocd" {
  name               = "${var.project}-iam-eks-argocd"
  assume_role_policy = data.aws_iam_policy_document.argocd_assume.json
}

# EKS checks the role as soon as it is asked to use it, and a role created seconds earlier is not
# yet visible everywhere in IAM: both fresh builds failed here with InvalidParameterException and
# worked on a retry minutes later. The wait makes the first build succeed.
resource "time_sleep" "argocd_role_propagation" {
  create_duration = "90s"

  depends_on = [aws_iam_role.argocd]
}

resource "aws_eks_capability" "argocd" {
  cluster_name              = local.eks.cluster_name
  capability_name           = "${var.project}-argocd"
  type                      = "ARGOCD"
  role_arn                  = aws_iam_role.argocd.arn
  delete_propagation_policy = "RETAIN"

  depends_on = [time_sleep.argocd_role_propagation]

  configuration {
    argo_cd {
      namespace = "argocd"

      aws_idc {
        idc_instance_arn = tolist(data.aws_ssoadmin_instances.main.arns)[0]
        idc_region       = var.identity_center_region
      }

      rbac_role_mapping {
        role = "ADMIN"

        identity {
          id   = data.aws_identitystore_user.admin.user_id
          type = "SSO_USER"
        }
      }
    }
  }
}

# Cluster admin, because Argo CD installs Kyverno, which brings its own cluster-wide types and
# roles. A cluster shared with other teams would get a narrower role and an AppProject per team.
resource "aws_eks_access_policy_association" "argocd" {
  cluster_name  = local.eks.cluster_name
  principal_arn = aws_iam_role.argocd.arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"

  access_scope {
    type = "cluster"
  }

  depends_on = [aws_eks_capability.argocd] # creating the capability creates the access entry
}

# Tells Argo CD that this cluster is a place it may deploy to (it does not assume so).
resource "kubernetes_secret_v1" "local_cluster" {
  metadata {
    name      = "local-cluster"
    namespace = "argocd"
    labels    = { "argocd.argoproj.io/secret-type" = "cluster" }
  }

  data = {
    name    = "local-cluster"
    server  = data.aws_eks_cluster.main.arn
    project = "default"
  }

  depends_on = [aws_eks_capability.argocd] # which creates the argocd namespace
}
