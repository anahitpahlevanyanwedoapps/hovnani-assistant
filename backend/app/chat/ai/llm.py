"""Chat model factory. The provider is chosen by settings.LLM_PROVIDER."""

from functools import lru_cache
from itertools import cycle
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.core.settings import get_settings

# Cites [1] and [2] so the fake flow also produces citations (markers without a passage are removed).
FAKE_ANSWER = (
    "Փորձեք ամեն երեկո պահպանել նույն հանգիստ ծեսը՝ լոգանք, գիրք և լույսերի մարում նույն ժամին [1]։ "
    "Երեխային պառկեցրեք քնկոտ, բայց դեռ արթուն վիճակում, որպեսզի սովորի ինքնուրույն քնել [2]։ "
    "(Փորձնական պատասխան)"
)


def hit_token_limit(response: Any) -> bool:
    """True when the model stopped because of max_tokens (the reply is cut off)."""
    meta = getattr(response, "response_metadata", None) or {}
    return (meta.get("stopReason") or meta.get("stop_reason")) == "max_tokens"


@lru_cache
def get_llm() -> BaseChatModel:
    settings = get_settings()

    if settings.llm_provider == "bedrock":
        if not settings.bedrock_model_id or not settings.aws_region:
            raise RuntimeError("LLM_PROVIDER=bedrock needs BEDROCK_MODEL_ID and AWS_REGION in backend/.env")
        from langchain_aws import ChatBedrockConverse  # imported lazily: boto3 is slow to import

        # Credentials: the default AWS chain (AWS_PROFILE locally, the instance IAM role on EC2).
        # The model id is used as-is, so cross-region inference profiles ("eu.…", "us.…") work.
        # temperature 0.3: calmer, more consistent wording (at the default 1.0 the model sometimes mixed
        # Russian / Korean words into Armenian replies)
        # max_tokens: room kept for the reply (LLM_MAX_TOKENS); a reply that hits it is flagged by `answer`
        return ChatBedrockConverse(
            model=settings.bedrock_model_id,
            region_name=settings.aws_region,
            temperature=0.3,
            max_tokens=settings.llm_max_tokens,
        )

    # cycle(): the cached model can answer any number of times. It streams word by word.
    return GenericFakeChatModel(messages=cycle([AIMessage(content=FAKE_ANSWER)]))
