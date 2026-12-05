"""Steps 4 and 5: write chunks to the Knowledge Base. `KnowledgeWriter` is the interface; providers:

none    -> get_writer() returns None: the pipeline stops at "chunked" (nothing leaves the server)
fake    -> in memory, every ingested chunk is INDEXED at once (tests / development; refused in production)
bedrock -> S3 put_object (chunk file + <key>.metadata.json) and bedrock-agent IngestKnowledgeBaseDocuments /
           GetKnowledgeBaseDocuments on BEDROCK_KB_ID + BEDROCK_KB_DATA_SOURCE_ID. Credentials: the default
           AWS chain only (the instance role on EC2). Needs s3:PutObject on the prefix and
           bedrock:IngestKnowledgeBaseDocuments / bedrock:GetKnowledgeBaseDocuments.
"""

import asyncio
import json
import logging
from functools import cache
from typing import Protocol

from app.core.settings import get_settings

log = logging.getLogger(__name__)

# both Bedrock calls accept at most 10 documents per request
BATCH_SIZE = 10
# errors that will not go away by trying again: the document fails instead of being retried
PERMANENT_ERROR_CODES = {
    "AccessDenied",
    "AccessDeniedException",
    "ValidationException",
    "ResourceNotFoundException",
    "NoSuchBucket",
}


class WriterError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.permanent = code in PERMANENT_ERROR_CODES


class KnowledgeWriter(Protocol):
    def uri(self, key: str) -> str:
        """The s3:// URI of a chunk key (Bedrock identifies documents by it)."""
        ...

    async def put_chunk(self, key: str, text: str, attributes: dict[str, str]) -> str:
        """Upload one chunk file and its .metadata.json; returns its URI."""
        ...

    async def ingest(self, uris: list[str]) -> None:
        """Ask the Knowledge Base to (re)index these chunk files."""
        ...

    async def statuses(self, uris: list[str]) -> dict[str, tuple[str, str | None]]:
        """{uri: (Bedrock status, reason)}: INDEXED, PENDING, IN_PROGRESS, FAILED, NOT_FOUND, ..."""
        ...


def metadata_json(attributes: dict[str, str]) -> bytes:
    return json.dumps({"metadataAttributes": attributes}, ensure_ascii=False).encode("utf-8")


def _batches(items: list[str]) -> list[list[str]]:
    return [items[i : i + BATCH_SIZE] for i in range(0, len(items), BATCH_SIZE)]


class FakeKnowledgeWriter:
    def __init__(self, bucket: str = "fake-bucket") -> None:
        self.bucket = bucket
        self.objects: dict[str, bytes] = {}  # key -> body (chunk files and .metadata.json files)
        self.indexed: set[str] = set()

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    async def put_chunk(self, key: str, text: str, attributes: dict[str, str]) -> str:
        self.objects[key] = text.encode("utf-8")
        self.objects[f"{key}.metadata.json"] = metadata_json(attributes)
        return self.uri(key)

    async def ingest(self, uris: list[str]) -> None:
        self.indexed.update(uris)

    async def statuses(self, uris: list[str]) -> dict[str, tuple[str, str | None]]:
        return {u: ("INDEXED", None) if u in self.indexed else ("NOT_FOUND", None) for u in uris}


class BedrockKnowledgeWriter:
    def __init__(self, bucket: str, knowledge_base_id: str, data_source_id: str, region: str) -> None:
        import boto3  # only when the bedrock writer is used

        self.bucket = bucket
        self.knowledge_base_id = knowledge_base_id
        self.data_source_id = data_source_id
        self.s3 = boto3.client("s3", region_name=region)
        self.agent = boto3.client("bedrock-agent", region_name=region)

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    async def _call(self, fn, **kwargs):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return await asyncio.to_thread(fn, **kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "ClientError")
            if code in ("AccessDenied", "AccessDeniedException"):
                log.error(
                    "ingest: AWS refused %s (%s): check the instance role's S3/Bedrock permissions", fn, code
                )
            raise WriterError(code, exc.response.get("Error", {}).get("Message", "")[:300]) from None
        except BotoCoreError as exc:
            raise WriterError(type(exc).__name__, str(exc)[:300]) from None

    async def put_chunk(self, key: str, text: str, attributes: dict[str, str]) -> str:
        await self._call(
            self.s3.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=text.encode("utf-8"),
            ContentType="text/markdown; charset=utf-8",
        )
        await self._call(
            self.s3.put_object,
            Bucket=self.bucket,
            Key=f"{key}.metadata.json",
            Body=metadata_json(attributes),
            ContentType="application/json",
        )
        return self.uri(key)

    async def ingest(self, uris: list[str]) -> None:
        for batch in _batches(uris):
            await self._call(
                self.agent.ingest_knowledge_base_documents,
                knowledgeBaseId=self.knowledge_base_id,
                dataSourceId=self.data_source_id,
                documents=[
                    {
                        "content": {"dataSourceType": "S3", "s3": {"s3Location": {"uri": uri}}},
                        "metadata": {"type": "S3_LOCATION", "s3Location": {"uri": f"{uri}.metadata.json"}},
                    }
                    for uri in batch
                ],
            )

    async def statuses(self, uris: list[str]) -> dict[str, tuple[str, str | None]]:
        result: dict[str, tuple[str, str | None]] = {}
        for batch in _batches(uris):
            response = await self._call(
                self.agent.get_knowledge_base_documents,
                knowledgeBaseId=self.knowledge_base_id,
                dataSourceId=self.data_source_id,
                documentIdentifiers=[{"dataSourceType": "S3", "s3": {"uri": uri}} for uri in batch],
            )
            for detail in response.get("documentDetails", []):
                uri = detail.get("identifier", {}).get("s3", {}).get("uri")
                if uri:
                    result[uri] = (detail.get("status", "UNKNOWN"), detail.get("statusReason"))
        return result


@cache
def _writer(provider: str) -> KnowledgeWriter | None:
    settings = get_settings()
    if provider == "fake":
        return FakeKnowledgeWriter()
    if provider == "bedrock":
        return BedrockKnowledgeWriter(
            settings.ingest_s3_bucket,
            settings.bedrock_kb_id,
            settings.bedrock_kb_data_source_id,
            settings.aws_region,
        )
    return None


def get_writer() -> KnowledgeWriter | None:
    """The configured writer (one per process), or None for KB_WRITER_PROVIDER=none."""
    return _writer(get_settings().kb_writer_provider)
