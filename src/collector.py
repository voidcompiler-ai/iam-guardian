"""
Pulls all IAM roles and their policies from Account B using a cross-account role.
Account A's Lambda assumes a read-only role in Account B via STS, then paginates
all IAM roles and fetches their inline and managed policies.
"""

import logging
import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)


def get_cross_account_session(reader_role_arn: str, session_name: str) -> boto3.Session:
    """Assume the reader role in Account B and return a boto3 session."""
    sts = boto3.client("sts")
    try:
        creds = sts.assume_role(
            RoleArn=reader_role_arn,
            RoleSessionName=session_name,
            DurationSeconds=3600,
        )["Credentials"]
    except ClientError as exc:
        raise RuntimeError(
            f"Failed to assume role {reader_role_arn}. "
            "Ensure Account A's Lambda execution role has sts:AssumeRole permission "
            f"and Account B's trust policy allows Account A. Details: {exc}"
        ) from exc

    return boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )


def _fetch_inline_policies(iam, role_name: str) -> dict[str, dict]:
    result = {}
    paginator = iam.get_paginator("list_role_policies")
    for page in paginator.paginate(RoleName=role_name):
        for policy_name in page["PolicyNames"]:
            try:
                doc = iam.get_role_policy(
                    RoleName=role_name, PolicyName=policy_name
                )["PolicyDocument"]
                result[policy_name] = doc
            except ClientError as exc:
                logger.warning("Could not fetch inline policy %s on %s: %s", policy_name, role_name, exc)
    return result


def _fetch_managed_policies(iam, role_name: str) -> list[dict]:
    result = []
    paginator = iam.get_paginator("list_attached_role_policies")
    for page in paginator.paginate(RoleName=role_name):
        for policy in page["AttachedPolicies"]:
            doc = {}
            try:
                meta = iam.get_policy(PolicyArn=policy["PolicyArn"])["Policy"]
                version = iam.get_policy_version(
                    PolicyArn=policy["PolicyArn"],
                    VersionId=meta["DefaultVersionId"],
                )["PolicyVersion"]
                doc = version["Document"]
            except ClientError as exc:
                logger.warning("Could not fetch managed policy %s: %s", policy["PolicyArn"], exc)
            result.append({
                "PolicyName": policy["PolicyName"],
                "PolicyArn": policy["PolicyArn"],
                "Document": doc,
            })
    return result


def collect_roles(reader_role_arn: str, session_name: str = "IAMGuardian") -> list[dict]:
    """
    Assume the reader role in Account B and return all IAM roles with their policies.

    Each role dict contains:
      RoleName, RoleArn, Path, CreateDate, Description,
      AssumeRolePolicyDocument, InlinePolicies, ManagedPolicies
    """
    logger.info("Assuming reader role in Account B: %s", reader_role_arn)
    session = get_cross_account_session(reader_role_arn, session_name)
    iam = session.client("iam")

    roles = []
    paginator = iam.get_paginator("list_roles")

    for page in paginator.paginate():
        for role in page["Roles"]:
            role_name = role["RoleName"]
            logger.info("Collecting role: %s", role_name)
            roles.append({
                "RoleName": role_name,
                "RoleArn": role["Arn"],
                "Path": role["Path"],
                "CreateDate": role["CreateDate"].isoformat(),
                "Description": role.get("Description", ""),
                "AssumeRolePolicyDocument": role.get("AssumeRolePolicyDocument", {}),
                "InlinePolicies": _fetch_inline_policies(iam, role_name),
                "ManagedPolicies": _fetch_managed_policies(iam, role_name),
            })

    logger.info("Collected %d roles from Account B", len(roles))
    return roles
