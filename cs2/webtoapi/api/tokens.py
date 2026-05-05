import math

import tiktoken


# In restricted networks, tiktoken's default behaviour of fetching BPE files
# from openaipublic.blob.core.windows.net stalls for ~20s (per attempt) in
# requests.get() before raising SSLEOFError. That blocking call runs on the
# asyncio event loop of chat2api and delays every chat completion by ~40s,
# which in turn makes 25s health checks time out. We monkey-patch
# tiktoken.load.read_file at module import time so any non-local blobpath
# fails immediately; callers of _safe_get_encoding then fall back to the
# byte-heuristic estimator without touching the network.
try:
    from tiktoken import load as _tiktoken_load

    _original_tiktoken_read_file = _tiktoken_load.read_file

    def _offline_only_read_file(blobpath):
        if isinstance(blobpath, str) and blobpath.startswith("file://"):
            return _original_tiktoken_read_file(blobpath)
        raise OSError(
            "tiktoken network download disabled in chat2api (restricted network). "
            f"blobpath={blobpath!r}"
        )

    _tiktoken_load.read_file = _offline_only_read_file
except Exception:
    pass


# Process-level memoization so the fast-fail path runs at most once per model.
_encoding_cache = {}


def _safe_get_encoding(model=None):
    """Best-effort encoder lookup.

    In restricted networks tiktoken cannot download its encoding files, so we
    fall through to the byte-heuristic estimator. Results (including None) are
    memoized per model to avoid paying the fast-fail cost repeatedly.
    """
    key = model or ""
    if key in _encoding_cache:
        return _encoding_cache[key]

    try:
        result = tiktoken.encoding_for_model(model)
    except Exception:
        try:
            result = tiktoken.get_encoding("cl100k_base")
        except Exception:
            result = None

    _encoding_cache[key] = result
    return result


def _estimate_text_tokens(text):
    # Rough fallback: ~1 token per 4 bytes for English/mixed text.
    if text is None:
        return 0
    s = str(text)
    b = len(s.encode("utf-8"))
    return max(1, b // 4)


async def calculate_image_tokens(width, height, detail):
    if detail == "low":
        return 85
    else:
        max_dimension = max(width, height)
        if max_dimension > 2048:
            scale_factor = 2048 / max_dimension
            new_width = int(width * scale_factor)
            new_height = int(height * scale_factor)
        else:
            new_width = width
            new_height = height

        width, height = new_width, new_height
        min_dimension = min(width, height)
        if min_dimension > 768:
            scale_factor = 768 / min_dimension
            new_width = int(width * scale_factor)
            new_height = int(height * scale_factor)
        else:
            new_width = width
            new_height = height

        width, height = new_width, new_height
        num_masks_w = math.ceil(width / 512)
        num_masks_h = math.ceil(height / 512)
        total_masks = num_masks_w * num_masks_h

        tokens_per_mask = 170
        total_tokens = total_masks * tokens_per_mask + 85

        return total_tokens


async def num_tokens_from_messages(messages, model=''):
    encoding = _safe_get_encoding(model)
    if model == "gpt-3.5-turbo-0301":
        tokens_per_message = 4
    else:
        tokens_per_message = 3
    num_tokens = 0
    for message in messages:
        num_tokens += tokens_per_message
        for key, value in message.items():
            if isinstance(value, list):
                for item in value:
                    if item.get("type") == "text":
                        text = item.get("text")
                        if encoding:
                            num_tokens += len(encoding.encode(text))
                        else:
                            num_tokens += _estimate_text_tokens(text)
                    if item.get("type") == "image_url":
                        pass
            else:
                if encoding:
                    num_tokens += len(encoding.encode(value))
                else:
                    num_tokens += _estimate_text_tokens(value)
    num_tokens += 3
    return num_tokens


async def num_tokens_from_content(content, model=None):
    encoding = _safe_get_encoding(model)
    if encoding:
        encoded_content = encoding.encode(content)
        return len(encoded_content)
    return _estimate_text_tokens(content)


async def split_tokens_from_content(content, max_tokens, model=None):
    encoding = _safe_get_encoding(model)
    if encoding:
        encoded_content = encoding.encode(content)
        len_encoded_content = len(encoded_content)
        if len_encoded_content >= max_tokens:
            content = encoding.decode(encoded_content[:max_tokens])
            return content, max_tokens, "length"
        return content, len_encoded_content, "stop"

    estimated = _estimate_text_tokens(content)
    if estimated >= max_tokens:
        # Fallback truncation without tokenizer: keep behavior bounded.
        approx_chars = max_tokens * 3
        return str(content)[:approx_chars], max_tokens, "length"
    return content, estimated, "stop"
