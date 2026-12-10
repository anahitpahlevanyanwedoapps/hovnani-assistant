"""Estimated model cost from token counts. Prices: LLM_PRICES (USD per 1M tokens, [input, output])."""

from app.core.settings import get_settings


def price_for(model_id: str | None) -> tuple[float, float] | None:
    """The price whose key is the longest part of `model_id`, or None if no key matches."""
    if not model_id:
        return None
    matches = [(key, price) for key, price in get_settings().llm_prices.items() if key and key in model_id]
    if not matches:
        return None
    return max(matches, key=lambda m: len(m[0]))[1]


def estimate_cost(model_id: str | None, input_tokens: int | None, output_tokens: int | None) -> float | None:
    """USD, or None when the model has no price or the token counts are unknown."""
    price = price_for(model_id)
    if price is None or input_tokens is None or output_tokens is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000
