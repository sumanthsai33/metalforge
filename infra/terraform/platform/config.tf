# The namespace and the two ConfigMaps the workloads read. They are not in Git, because the database
# address and secret are new on every rebuild (decision 014).

resource "kubernetes_namespace_v1" "inventory" {
  metadata {
    name = "inventory"
    labels = {
      # Reject pods that run as root, mount host paths or add capabilities.
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_config_map_v1" "db" {
  metadata {
    name      = "inventory-db"
    namespace = kubernetes_namespace_v1.inventory.metadata[0].name
  }

  data = {
    DB_HOST              = local.db.endpoint
    DB_NAME              = local.db.database_name
    DB_MASTER_SECRET_ARN = local.db.master_secret_arn
    AWS_REGION           = var.region
  }
}

# Who may call the inventory API, and with which scope (decisions 010 and 011). Keys are
# "<account>/<role name>". Changing access is a reviewed change to this file.
resource "kubernetes_config_map_v1" "auth" {
  metadata {
    name      = "inventory-auth"
    namespace = kubernetes_namespace_v1.inventory.metadata[0].name
  }

  data = {
    AUTH_ROLES = jsonencode(merge(
      { for name in data.aws_iam_roles.sso_admin.names : "${local.account_id}/${name}" => "write" },
      {
        "${local.account_id}/${local.db.api_reader_role_name}" = "read"
        "${local.account_id}/${aws_iam_role.agent.name}"       = "read" # the AI agent: can look, never change
        "${local.account_id}/${local.fleet.node_role_name}"    = "self"
        "${local.account_id}/${aws_iam_role.operator.name}"    = "write" # removes dead servers' records
      },
    ))
  }
}
