"""Steps 4 and 5: write chunks to the Knowledge Base. `KnowledgeWriter` is the interface; providers:

none    -> get_writer() returns None: the pipeline stops at "chunked" (nothing leaves the server)
fake    -> in memory, every ingested chunk is INDEXED at once (tests / development; refused in production)
bedrock -> S3 put_object / delete_objects (chunk file + <key>.metadata.json) and bedrock-agent
           IngestKnowledgeBaseDocuments / GetKnowledgeBaseDocuments / DeleteKnowledgeBaseDocuments on
           BEDROCK_KB_ID + BEDROCK_KB_DATA_SOURCE_ID. Credentials: the default AWS chain only (the instance
           role on EC2). Needs s3:PutObject + s3:DeleteObject on the prefix and
           bedrock:IngestKnowledgeBaseDocuments / GetKnowledgeBaseDocuments / DeleteKnowledgeBaseDocuments.
"""

import asyncio
import json
import logging
import re
from functools import cache
from typing import Protocol

from app.core.settings import get_settings

log = logging.getLogger(__name__)

# the Bedrock document calls accept at most 10 documents per request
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

    async def delete(self, keys: list[str]) -> None:
        """Remove these chunk files from the Knowledge Base index, then from S3 (with their .metadata.json),
        so a later full sync can't bring them back. Keys that are already gone are not an error."""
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
        self.ingested: list[str] = []  # every uri ever sent to ingest(), in order (tests count re-embeds)
        self.deleted: list[str] = []  # every key ever deleted, in order

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    async def put_chunk(self, key: str, text: str, attributes: dict[str, str]) -> str:
        self.objects[key] = text.encode("utf-8")
        self.objects[f"{key}.metadata.json"] = metadata_json(attributes)
        return self.uri(key)

    async def ingest(self, uris: list[str]) -> None:
        self.indexed.update(uris)
        self.ingested.extend(uris)

    async def statuses(self, uris: list[str]) -> dict[str, tuple[str, str | None]]:
        return {u: ("INDEXED", None) if u in self.indexed else ("NOT_FOUND", None) for u in uris}

    def retrieve(self, query: str, collection: str, k: int, age_group: str | None = None) -> list[dict]:
        """A stand-in for Bedrock Retrieve over what this fake Knowledge Base has indexed, in the same
        result shape: filtered by `collection` (and `age_group` in [age_group, "all"], as kb.retrieve_filter)
        like the chat's search, scored by the share of the query's words found in the chunk (a crude
        substitute for vector similarity). Demos and tests only."""
        words = _words(query)
        results = []
        for uri in self.indexed:
            key = uri.removeprefix(self.uri(""))
            attributes = json.loads(self.objects[f"{key}.metadata.json"])["metadataAttributes"]
            if attributes.get("collection") != collection:
                continue
            if age_group and attributes.get("age_group") not in (age_group, "all"):
                continue
            text = self.objects[key].decode("utf-8")
            score = len(words & _words(text)) / len(words) if words else 0.0
            results.append(
                {
                    "content": {"text": text},
                    "metadata": attributes,
                    "location": {"s3Location": {"uri": uri}},
                    "score": round(score, 4),
                }
            )
        results.sort(key=lambda r: (-r["score"], r["location"]["s3Location"]["uri"]))
        return results[:k]

    async def delete(self, keys: list[str]) -> None:
        for key in keys:
            self.indexed.discard(self.uri(key))
            self.objects.pop(key, None)
            self.objects.pop(f"{key}.metadata.json", None)
            self.deleted.append(key)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 2}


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

    async def delete(self, keys: list[str]) -> None:
        # the index first: once that is done the chunk is out of every search, even if S3 fails
        for batch in _batches(keys):
            await self._call(
                self.agent.delete_knowledge_base_documents,
                knowledgeBaseId=self.knowledge_base_id,
                dataSourceId=self.data_source_id,
                documentIdentifiers=[{"dataSourceType": "S3", "s3": {"uri": self.uri(k)}} for k in batch],
            )
        objects = [{"Key": name} for key in keys for name in (key, f"{key}.metadata.json")]
        for start in range(0, len(objects), 1000):  # delete_objects takes at most 1000 keys
            response = await self._call(
                self.s3.delete_objects,
                Bucket=self.bucket,
                Delete={"Objects": objects[start : start + 1000], "Quiet": True},
            )
            errors = response.get("Errors") or []
            if errors:
                raise WriterError(errors[0].get("Code", "DeleteFailed"), errors[0].get("Message", "")[:300])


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
