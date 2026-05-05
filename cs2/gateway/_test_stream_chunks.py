"""精确测每个 SSE chunk 到达时刻 (Python httpx, 跳过 SSH/awk 噪音)."""
import httpx, time, sys

URL = sys.argv[1] if len(sys.argv) > 1 else "https://gemini-bridge.tejiaapi.com/v1/chat/completions"
KEY = sys.argv[2] if len(sys.argv) > 2 else "sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069"
LABEL = sys.argv[3] if len(sys.argv) > 3 else URL

body = {
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": True,
}

print(f"=== {LABEL} ===")
t0 = time.monotonic()
with httpx.stream(
    "POST", URL,
    headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    json=body,
    timeout=httpx.Timeout(60.0, connect=10.0, read=60.0),
) as r:
    cnt = 0
    chunks = []
    for raw in r.iter_lines():
        if raw and raw.startswith("data:"):
            cnt += 1
            ms = int((time.monotonic() - t0) * 1000)
            chunks.append(ms)
            if cnt <= 25:
                preview = raw[:80].replace("\n", "\\n")
                print(f"  #{cnt:2d} +{ms:5d}ms  {preview}")
    if chunks:
        first = chunks[0]
        last = chunks[-1]
        # 计算每相邻 chunk 的间隔
        gaps = [chunks[i] - chunks[i-1] for i in range(1, len(chunks))]
        avg_gap = sum(gaps) // max(1, len(gaps))
        max_gap = max(gaps) if gaps else 0
        print(f"\n  total: {cnt} chunks")
        print(f"  first chunk +{first}ms, last +{last}ms, span: {last-first}ms")
        print(f"  avg gap: {avg_gap}ms, max gap: {max_gap}ms")
