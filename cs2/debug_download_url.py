"""Resolve signed URL for an image file_id using ChatService."""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).parent / "webtoapi"
sys.path.insert(0, str(ROOT))


async def main():
    from chatgpt.ChatService import ChatService  # type: ignore

    conv_id = sys.argv[1]
    file_id = sys.argv[2]

    host_tok = Path(__file__).parent / "webtoapi" / "data" / "token.txt"
    container_tok = Path("/app/data/token.txt")
    tok_file = container_tok if container_tok.exists() else host_tok
    jwt = ""
    for line in tok_file.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("eyJ"):
            jwt = s
            break

    svc = ChatService(jwt)
    await svc.set_dynamic_data({
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "ping"}],
        "stream": True,
    })
    await svc.get_chat_requirements()

    print(f"--- get_attachment_url ({conv_id}, {file_id}) ---")
    url = await svc.get_attachment_url(file_id, conv_id)
    print("attachment url:", url[:200] if url else "(empty)")

    if not url:
        print("--- fallback get_download_url ---")
        url = await svc.get_download_url(file_id)
        print("download url:", url[:200] if url else "(empty)")

    await svc.close_client()


if __name__ == "__main__":
    asyncio.run(main())
