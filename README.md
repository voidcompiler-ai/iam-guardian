# IAM Guardian

AWS Lambda running in **Account A (master)** that assumes a read-only role in **Account B**, pulls all IAM roles and policies, and dumps them as JSON into an S3 bucket in Account A.

---

## Architecture

```
Account A — master (Lambda + S3)         Account B — source (IAM data lives here)
┌──────────────────────────────┐         ┌──────────────────────────────┐
│                              │         │                              │
│  Lambda: IAMGuardian         │─────────►  IAMGuardianReader role      │
│  Execution role: read STS+S3 │  Assume │  (read-only IAM permissions) │
│                              │◄─────────  Trust: allows Account A     │
│  S3: iam-guardian-bucket     │  temp   │                              │
│    iam-dumps/YYYY/MM/DD/...  │  creds  └──────────────────────────────┘
└──────────────────────────────┘
```

---

## S3 output format

```
s3://your-bucket/
  iam-dumps/
    2025/01/15/120000Z_iam_dump.json
    2025/01/16/120000Z_iam_dump.json
```

Each file:
```json
{
  "collected_at": "2025-01-15T12:00:00+00:00",
  "source_role_arn": "arn:aws:iam::222222222222:role/IAMGuardianReader",
  "total_roles": 42,
  "roles": [
    {
      "RoleName": "my-app-role",
      "RoleArn": "arn:aws:iam::222222222222:role/my-app-role",
      "Path": "/",
      "CreateDate": "2023-06-01T10:00:00",
      "Description": "",
      "AssumeRolePolicyDocument": { ... },
      "InlinePolicies": { "MyInlinePolicy": { ... } },
      "ManagedPolicies": [
        {
          "PolicyName": "AmazonS3ReadOnlyAccess",
          "PolicyArn": "arn:aws:iam::aws:policy/AmazonS3ReadOnlyAccess",
          "Document": { ... }
        }
      ]
    }
  ]
}
```

---

## One-time AWS Setup

### Step 1 — Create the reader role in Account B

Edit `iam/account_b_reader_role_trust_policy.json` — replace `ACCOUNT_A_ID` with your Account A account ID.

```bash
aws iam create-role \
  --role-name IAMGuardianReader \
  --assume-role-policy-document file://iam/account_b_reader_role_trust_policy.json \
  --profile account-b-admin

aws iam put-role-policy \
  --role-name IAMGuardianReader \
  --policy-name IAMReadOnly \
  --policy-document file://iam/account_b_reader_role_permissions_policy.json \
  --profile account-b-admin
```

### Step 2 — Create the Lambda execution role in Account A

Edit `iam/account_a_lambda_execution_role_policy.json` — replace `ACCOUNT_B_ID` and `YOUR_BUCKET_NAME`.

```bash
aws iam create-role \
  --role-name IAMGuardianLambdaRole \
  --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{
      "Effect": "Allow",
      "Principal": {"Service": "lambda.amazonaws.com"},
      "Action": "sts:AssumeRole"
    }]
  }' \
  --profile account-a-admin

aws iam put-role-policy \
  --role-name IAMGuardianLambdaRole \
  --policy-name IAMGuardianPolicy \
  --policy-document file://iam/account_a_lambda_execution_role_policy.json \
  --profile account-a-admin
```

### Step 3 — Create the S3 bucket in Account A

```bash
aws s3api create-bucket \
  --bucket your-iam-guardian-bucket \
  --region us-east-1 \
  --profile account-a-admin

aws s3api put-public-access-block \
  --bucket your-iam-guardian-bucket \
  --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true" \
  --profile account-a-admin
```

---

## Deploy the Lambda

### Package

```bash
pip install -r requirements.txt -t package/
cp -r src package/
cp lambda_function.py package/
cd package && zip -r ../iam_guardian.zip . && cd ..
```

### Create the function

```bash
aws lambda create-function \
  --function-name IAMGuardian \
  --runtime python3.12 \
  --role arn:aws:iam::ACCOUNT_A_ID:role/IAMGuardianLambdaRole \
  --handler lambda_function.lambda_handler \
  --zip-file fileb://iam_guardian.zip \
  --timeout 300 \
  --memory-size 256 \
  --environment Variables="{
    ACCOUNT_B_READER_ROLE_ARN=arn:aws:iam::ACCOUNT_B_ID:role/IAMGuardianReader,
    S3_BUCKET_NAME=your-iam-guardian-bucket,
    S3_KEY_PREFIX=iam-dumps
  }" \
  --profile account-a-admin
```

### Update after code changes

```bash
pip install -r requirements.txt -t package/
cp -r src package/ && cp lambda_function.py package/
cd package && zip -r ../iam_guardian.zip . && cd ..
aws lambda update-function-code \
  --function-name IAMGuardian \
  --zip-file fileb://iam_guardian.zip \
  --profile account-a-admin
```

---

## Environment variables (Lambda)

| Variable | Required | Description |
|---|---|---|
| `ACCOUNT_B_READER_ROLE_ARN` | Yes | ARN of the reader role in Account B |
| `S3_BUCKET_NAME` | Yes | S3 bucket in Account A for the dump |
| `S3_KEY_PREFIX` | No | S3 key prefix (default: `iam-dumps`) |
| `ASSUME_ROLE_SESSION_NAME` | No | STS session name in Account B CloudTrail (default: `IAMGuardian`) |

---

## Scheduling (optional)

Run daily via EventBridge Scheduler:

```bash
aws events put-rule \
  --name IAMGuardianDaily \
  --schedule-expression "cron(0 6 * * ? *)" \
  --profile account-a-admin

aws events put-targets \
  --rule IAMGuardianDaily \
  --targets "Id=1,Arn=arn:aws:lambda:us-east-1:ACCOUNT_A_ID:function:IAMGuardian" \
  --profile account-a-admin

aws lambda add-permission \
  --function-name IAMGuardian \
  --statement-id EventBridgeInvoke \
  --action lambda:InvokeFunction \
  --principal events.amazonaws.com \
  --source-arn arn:aws:events:us-east-1:ACCOUNT_A_ID:rule/IAMGuardianDaily \
  --profile account-a-admin
```

---

## Security notes

- `.env` and `output/` are gitignored — never commit them
- The reader role in Account B has **8 read-only IAM actions** — no write permissions
- Use the `ExternalId` in Account B's trust policy to prevent [confused deputy attacks](https://docs.aws.amazon.com/IAM/latest/UserGuide/confused-deputy.html)
- S3 objects are server-side encrypted (`AES256`)
- The Lambda execution role's S3 permission is scoped to the specific key prefix only
