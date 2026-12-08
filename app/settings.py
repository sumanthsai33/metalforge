"""Configuration from environment variables (12-factor). Nothing secret has a default."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="METALFORGE_")

    # SQLAlchemy URL without a password, e.g.
    # postgresql+psycopg://inventory_app@db.example:5432/inventory?sslmode=verify-full&sslrootcert=...
    # Unset means in-memory storage (local development, unit tests).
    database_url: str | None = None

    # Connections kept open per process. Two replicas x 5 stays far below
    # the ~80 connections a db.t4g.micro allows.
    db_pool_size: int = 5

    # Log in with a short-lived RDS IAM token instead of a password. AWS credentials come from
    # the environment (EKS Pod Identity in the cluster).
    db_iam_auth: bool = False

    # Region the token is signed for. Explicit on purpose: botocore ignores AWS_REGION and only
    # reads AWS_DEFAULT_REGION or a config file, so relying on either would be fragile.
    aws_region: str | None = None
