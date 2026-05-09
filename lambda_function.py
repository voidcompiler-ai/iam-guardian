"""
IAM Guardian Lambda — runs in Account A (master).
Assumes a read-only role in Account B, pulls all IAM roles + policies,
and dumps them as JSON into an S3 bucket in Account A.

Required environment variables:
  ACCOUNT_B_READER_ROLE_ARN  ARN of the read-only role in Account B
  S3_BUCKET_NAME             S3 bucket in Account A to store the dump

Optional environment variables:
  S3_KEY_PREFIX              Prefix for the S3 object key (default: "iam-dumps")
  ASSUME_ROLE_SESSION_NAME   STS session name visible in Account B CloudTrail (default: "IAMGuardian")
"""

import json
import logging
import os
from datetime import datetime, timezone

import boto3

from src.collector import collect_roles

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise EnvironmentError(f"Required environment variable '{name}' is not set.")
    return value


def _s3_key(prefix: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y/%m/%d/%H%M%SZ")
    return f"{prefix.rstrip('/')}/{ts}_iam_dump.json"


def lambda_handler(event, context):
    reader_role_arn = _require_env("ACCOUNT_B_READER_ROLE_ARN")
    bucket_name     = _require_env("S3_BUCKET_NAME")
    key_prefix      = os.environ.get("S3_KEY_PREFIX", "iam-dumps")
    session_name    = os.environ.get("ASSUME_ROLE_SESSION_NAME", "IAMGuardian")

    # Pull IAM data from Account B
    roles = collect_roles(reader_role_arn=reader_role_arn, session_name=session_name)

    payload = {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "source_role_arn": reader_role_arn,
        "total_roles": len(roles),
        "roles": roles,
    }

    # Dump to S3 in Account A
    s3_key = _s3_key(key_prefix)
    s3 = boto3.client("s3")
    s3.put_object(
        Bucket=bucket_name,
        Key=s3_key,
        Body=json.dumps(payload, indent=2, default=str),
        ContentType="application/json",
        ServerSideEncryption="AES256",
    )

    logger.info("Dumped %d roles to s3://%s/%s", len(roles), bucket_name, s3_key)

    return {
        "statusCode": 200,
        "bucket": bucket_name,
        "key": s3_key,
        "total_roles": len(roles),
    }
