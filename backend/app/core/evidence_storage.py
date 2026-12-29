import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import settings


def get_s3_client():
    if not all([settings.evidence_s3_bucket, settings.evidence_s3_access_key, settings.evidence_s3_secret_key]):
        raise RuntimeError("Private evidence storage is not configured")
    return boto3.client(
        "s3",
        endpoint_url=settings.evidence_s3_endpoint_url or None,
        region_name=settings.evidence_s3_region,
        aws_access_key_id=settings.evidence_s3_access_key,
        aws_secret_access_key=settings.evidence_s3_secret_key,
    )


def put_private_object(key: str, content: bytes, content_type: str) -> None:
    try:
        get_s3_client().put_object(
            Bucket=settings.evidence_s3_bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            # Explicitly request S3-managed AES-256 encryption for every evidence object.
            # Providers that cannot honor this must fail the upload rather than store plaintext.
            ServerSideEncryption="AES256",
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError("Private evidence upload failed") from exc


def get_private_object(key: str) -> bytes:
    try:
        response = get_s3_client().get_object(Bucket=settings.evidence_s3_bucket, Key=key)
        return response["Body"].read()
    except (BotoCoreError, ClientError, KeyError) as exc:
        raise RuntimeError("Private evidence download failed") from exc


def delete_private_object(key: str) -> None:
    try:
        get_s3_client().delete_object(Bucket=settings.evidence_s3_bucket, Key=key)
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError("Private evidence cleanup failed") from exc
