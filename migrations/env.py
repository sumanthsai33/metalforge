"""Runs migrations against METALFORGE_DATABASE_URL. Invoked by `alembic upgrade head`."""

from logging.config import fileConfig

from alembic import context

from app.db import make_engine, metadata, rds_iam_token_provider
from app.settings import Settings

config = context.config
if config.config_file_name is not None:
    # Keep loggers that already exist: the default would silence the app's when run in-process.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

settings = Settings()
if not settings.database_url:
    raise SystemExit("METALFORGE_DATABASE_URL must be set to run migrations")


def run_migrations_online() -> None:
    # A single connection: one migration run, nothing to pool.
    tokens = rds_iam_token_provider(settings.aws_region) if settings.db_iam_auth else None
    engine = make_engine(settings.database_url, pool_size=1, token_provider=tokens)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=metadata,  # what autogenerate compares the database against
            compare_type=True,  # also detect column type changes
        )
        # One transaction for the whole run: a failing migration leaves no half-applied schema.
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations_online()
