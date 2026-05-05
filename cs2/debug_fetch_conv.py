"""Quick debug: GET /backend-api/conversation/{id} using chat2api ChatService."""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent / "webtoapi"
sys.path.insert(0, str(ROOT))


async def main():
    from chatgpt.ChatService import ChatService  # type: ignore

    conv_id = sys.argv[1] if len(sys.argv) > 1 else "69e2ddce-830c-83e8-870d-eb4f12fceef1"
    # In container: /app/data/token.txt; on host: webtoapi/data/token.txt
    host_tok = Path(__file__).parent / "webtoapi" / "data" / "token.txt"
    container_tok = Path("/app/data/token.txt")
    tok_file = container_tok if container_tok.exists() else host_tok
    jwt = ""
    for line in tok_file.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("eyJ"):
            jwt = s
            break
    if not jwt:
        raise SystemExit("no JWT in token.txt")

    svc = ChatService(jwt)
    await svc.set_dynamic_data({
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "ping"}],
        "stream": True,
    })
    await svc.get_chat_requirements()

    url = f"{svc.base_url}/conversation/{conv_id}"
    headers = svc.base_headers.copy()
    r = await svc.s.get(url, headers=headers, timeout=20)
    print("status:", r.status_code)
    text = r.text
    print("len:", len(text))
    try:
        data = r.json()
        mapping = data.get("mapping") or {}
        print(f"mapping size: {len(mapping)}")
        for mid, node in mapping.items():
            msg = (node or {}).get("message") or {}
            if not msg:
                continue
            author = (msg.get("author") or {}).get("role")
            content = msg.get("content") or {}
            ctype = content.get("content_type")
            parts = content.get("parts") or []
            ptrs = []
            for p in parts:
                if isinstance(p, dict):
                    ap = p.get("asset_pointer") or ""
                    if ap:
                        ptrs.append(ap)
                elif isinstance(p, str) and "file-" in p:
                    ptrs.append(p[:120])
            summary_parts = []
            for p in parts[:1]:
                if isinstance(p, str):
                    summary_parts.append(p[:80])
                elif isinstance(p, dict):
                    summary_parts.append(json.dumps(p, ensure_ascii=False)[:120])
            print(
                f"  [{author}] ctype={ctype} "
                f"parts={len(parts)} ptrs={ptrs} first_part={summary_parts}"
            )
    except Exception as e:
        print("json error:", e)
        print(text[:800])

    await svc.close_client()


if __name__ == "__main__":
    asyncio.run(main())
