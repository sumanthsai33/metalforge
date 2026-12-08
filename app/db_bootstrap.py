"""One-time database setup: schema and least-privilege roles. Safe to run again.

Runs as the RDS master user (a Kubernetes Job, before the first migration):
    python -m app.db_bootstrap

Roles created:
    inventory_owner     NOLOGIN; owns the schema and every table in it
    inventory_migrator  LOGIN (IAM); acts as inventory_owner, so it can change tables
    inventory_app       LOGIN (IAM); reads and writes rows, cannot change tables
"""

import json
import logging
import os

import psycopg
from psycopg import sql

from app.logs import configure_logging

logger = logging.getLogger("metalforge.db_bootstrap")

SCHEMA = "inventory"
OWNER = "inventory_owner"
MIGRATOR = "inventory_migrator"
APP = "inventory_app"


def bootstrap(conn: psycopg.Connection, database: str, admin: str) -> None:
    """Create schema, roles and grants. `admin` is the user running this (the RDS master)."""
    ident = sql.Identifier

    def run(statement: sql.Composable) -> None:
        conn.execute(statement)

    def role_exists(name: str) -> bool:
        row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
        return row is not None

    # Roles are created once; their attributes are re-asserted on every run.
    for role, login in [(OWNER, False), (MIGRATOR, True), (APP, True)]:
        if not role_exists(role):
            run(sql.SQL("CREATE ROLE {} NOLOGIN").format(ident(role)))
        attrs = "LOGIN" if login else "NOLOGIN"
        run(sql.SQL("ALTER ROLE {} " + attrs).format(ident(role)))

    # The master must be a member of the owner to create a schema it owns. The migrator becomes the
    # owner for its whole session (SET role), so every table it creates belongs to inventory_owner.
    run(sql.SQL("GRANT {} TO {}").format(ident(OWNER), ident(admin)))
    run(sql.SQL("GRANT {} TO {}").format(ident(OWNER), ident(MIGRATOR)))
    run(sql.SQL("ALTER ROLE {} SET role = {}").format(ident(MIGRATOR), ident(OWNER)))

    # Only the two login roles may connect; PUBLIC loses the default CONNECT right.
    run(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(ident(database)))
    for role in (MIGRATOR, APP):
        run(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(ident(database), ident(role)))

    run(
        sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
            ident(SCHEMA), ident(OWNER)
        )
    )
    run(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(ident(SCHEMA), ident(APP)))
    for role in (MIGRATOR, APP):
        run(sql.SQL("ALTER ROLE {} SET search_path = {}").format(ident(role), ident(SCHEMA)))

    # Tables the owner creates later (through migrations) are readable and writable by the app.
    run(
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}"
        ).format(ident(OWNER), ident(SCHEMA), ident(APP))
    )
    # Same rights on tables that already exist (a re-run after migrations).
    run(
        sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}").format(
            ident(SCHEMA), ident(APP)
        )
    )

    # RDS only: rds_iam lets a role log in with an IAM token instead of a password.
    # The role does not exist on plain PostgreSQL (local development and tests).
    if role_exists("rds_iam"):
        for role in (MIGRATOR, APP):
            run(sql.SQL("GRANT rds_iam TO {}").format(ident(role)))


def _master_credentials(secret_arn: str, region: str) -> dict[str, str]:
    """The RDS-managed secret holds {"username": ..., "password": ...}."""
    import boto3

    client = boto3.client("secretsmanager", region_name=region)
    return json.loads(client.get_secret_value(SecretId=secret_arn)["SecretString"])


def main() -> None:
    configure_logging()
    host = os.environ["METALFORGE_DB_HOST"]
    database = os.environ["METALFORGE_DB_NAME"]
    region = os.environ["METALFORGE_AWS_REGION"]
    creds = _master_credentials(os.environ["METALFORGE_DB_MASTER_SECRET_ARN"], region)
    # sslmode and sslrootcert come from the standard PGSSLMODE / PGSSLROOTCERT variables.
    with psycopg.connect(
        host=host, dbname=database, user=creds["username"], password=creds["password"]
    ) as conn:
        bootstrap(conn, database, creds["username"])  # one transaction; commits on exit
    logger.info("database bootstrap complete")


if __name__ == "__main__":
    main()
