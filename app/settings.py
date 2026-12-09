"""Configuration from environment variables (12-factor). Nothing secret has a default."""

from typing import Literal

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

    # Who may call the API (decision 010). The API refuses to start unless these are set or
    # `auth_disabled` is true, so a missing variable can never leave it open by accident.
    #
    # Name of this API, signed into every caller's request so a request meant for another service
    # cannot be replayed here.
    auth_audience: str | None = None
    # JSON object of "<account id>/<role name>": "read" | "write", for example
    # {"123456789012/metalforge-iam-agent": "read"}.
    auth_roles: dict[str, Literal["read", "write", "self"]] = {}
    # STS endpoints a caller may sign for; callers must use one of these exactly.
    auth_sts_urls: list[str] = ["https://sts.ap-south-1.amazonaws.com/"]
    # Local development and tests only: accept anyone.
    auth_disabled: bool = False
