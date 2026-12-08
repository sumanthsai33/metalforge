"""RDS IAM tokens are signed locally: no AWS account or network is needed to test them."""

import pytest

from app.db import rds_iam_token_provider


def test_token_is_signed_for_host_user_and_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    # Obviously fake credentials; the token is only signed, never sent anywhere in this test.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-fake-key-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-fake-secret")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")

    token = rds_iam_token_provider()("db.example.internal", 5432, "inventory_app")

    assert token.startswith("db.example.internal:5432/?Action=connect&DBUser=inventory_app")
    assert "X-Amz-Signature=" in token
    assert "X-Amz-Expires=900" in token  # 15 minutes, the RDS maximum
