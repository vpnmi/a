"""Detect if a response contains image or video content."""
import re

IMAGE_PATTERNS = [
    r'data:image/',
    r'oaiusercontent\.com',
    r'\.png["\s\)\]]',
    r'\.jpg["\s\)\]]',
    r'\.jpeg["\s\)\]]',
    r'\.webp["\s\)\]]',
    r'!\[.*?\]\(https?://.*?\)',
    r'generated.*image',
    r'here.*image',
    r'DALL[·\-]?E',
    r'image_url',
    r'blob\.core\.windows\.net',
]

VIDEO_PATTERNS = [
    r'\.mp4["\s\)\]]',
    r'\.webm["\s\)\]]',
    r'video_url',
    r'generated.*video',
    r'here.*video',
    r'veo[_\-]',
]

IMAGE_MODEL_KEYWORDS = ["image", "imagen", "dall-e", "dalle"]
VIDEO_MODEL_KEYWORDS = ["video", "veo"]


def detect_call_type(model: str, response_text: str) -> str:
    """Detect call type from model name and response content.
    Returns: 'text', 'image', or 'video'
    """
    model_lower = (model or "").lower()

    for kw in VIDEO_MODEL_KEYWORDS:
        if kw in model_lower:
            return "video"
    for kw in IMAGE_MODEL_KEYWORDS:
        if kw in model_lower:
            return "image"

    resp_lower = (response_text or "")[:5000]
    for pattern in VIDEO_PATTERNS:
        if re.search(pattern, resp_lower, re.IGNORECASE):
            return "video"
    for pattern in IMAGE_PATTERNS:
        if re.search(pattern, resp_lower, re.IGNORECASE):
            return "image"

    return "text"


def get_feature_for_quota(provider: str, call_type: str) -> str:
    """Map provider+call_type to quota feature key."""
    if call_type == "image":
        return f"{provider}_image"
    elif call_type == "video":
        return f"{provider}_video"
    return None
