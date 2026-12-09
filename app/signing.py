"""The caller's side of decision 010: turn the AWS credentials you already have into a token.

An EC2 instance profile, a pod's Pod Identity role and your SSO login all give botocore temporary
credentials. We sign an `sts:GetCallerIdentity` request with them, for this API only, and send the
signed request as the token. It proves which role you hold and carries no secret a thief could
reuse: the signature is valid for 60 seconds, for this one request, for this one API.

From a terminal:

    curl -H "Authorization: $(python -m app.signing --region ap-south-1 --audience NAME)" URL
"""

import argparse
import base64
import json
import os
import sys
from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import ReadOnlyCredentials

from app.auth import AUDIENCE_HEADER, BODY, SCHEME

CONTENT_TYPE = "application/x-www-form-urlencoded; charset=utf-8"


def sts_url(region: str) -> str:
    """The regional endpoint. The global one lives in us-east-1, an outage we need not share."""
    return f"https://sts.{region}.amazonaws.com/"


def sign(credentials: ReadOnlyCredentials, region: str, audience: str) -> str:
    """The token for one request: base64 JSON of the signed STS call (see auth.IamVerifier)."""
    url = sts_url(region)
    request = AWSRequest(
        method="POST",
        url=url,
        data=BODY,
        headers={"Content-Type": CONTENT_TYPE, AUDIENCE_HEADER: audience},
    )
    SigV4Auth(credentials, "sts", region).add_auth(request)
    headers = {"Host": urlsplit(url).netloc, **dict(request.headers.items())}
    return base64.b64encode(
        json.dumps({"url": url, "body": BODY, "headers": headers}).encode()
    ).decode()


def authorization_header(region: str, audience: str, profile: str | None = None) -> str:
    """The full `Authorization` header value, from whatever credentials boto3 can find."""
    credentials = boto3.Session(profile_name=profile).get_credentials()
    if credentials is None:
        raise SystemExit("no AWS credentials found (aws sso login, or run on an instance profile)")
    return f"{SCHEME} {sign(credentials.get_frozen_credentials(), region, audience)}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Print an Authorization header for the API.")
    # Explicit on purpose: botocore ignores AWS_REGION, so a guessed default would sign for the
    # wrong endpoint and fail later with a confusing 401.
    parser.add_argument("--region", default=os.environ.get("METALFORGE_AWS_REGION"))
    parser.add_argument("--audience", default=os.environ.get("METALFORGE_AUTH_AUDIENCE"))
    parser.add_argument("--profile", default=None, help="AWS profile, for example metalforge")
    args = parser.parse_args(argv)
    if not args.region or not args.audience:
        parser.error(
            "--region and --audience are required (or METALFORGE_AWS_REGION / _AUTH_AUDIENCE)"
        )
    sys.stdout.write(authorization_header(args.region, args.audience, args.profile) + "\n")


if __name__ == "__main__":
    main()
