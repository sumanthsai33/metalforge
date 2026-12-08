"""RDS IAM tokens are signed locally: no AWS account or network is needed to test them."""

import pytest

from app.db import rds_iam_token_provider


@pytest.fixture(autouse=True)
def no_local_aws_config(monkeypatch: pytest.MonkeyPatch) -> None:
    # Hide the developer's ~/.aws config and profile, so the test behaves exactly as on a CI
    # runner (which has none). A local profile once hid a missing-region bug here.
    monkeypatch.setenv("AWS_CONFIG_FILE", "/dev/null")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/dev/null")
    for var in ("AWS_PROFILE", "AWS_DEFAULT_REGION", "AWS_REGION"):
        monkeypatch.delenv(var, raising=False)
    # Obviously fake credentials; the token is only signed, never sent anywhere.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-fake-key-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-fake-secret")


def test_token_is_signed_for_host_user_and_connect() -> None:
    token = rds_iam_token_provider("ap-south-1")("db.example.internal", 5432, "inventory_app")

    assert token.startswith("db.example.internal:5432/?Action=connect&DBUser=inventory_app")
    assert "X-Amz-Signature=" in token
    assert "X-Amz-Expires=900" in token  # 15 minutes, the RDS maximum
    assert "%2Fap-south-1%2Frds-db%2F" in token  # signed for this region and service


def test_missing_region_fails_at_startup_not_at_first_query() -> None:
    with pytest.raises(ValueError, match="METALFORGE_AWS_REGION"):
        rds_iam_token_provider(None)
