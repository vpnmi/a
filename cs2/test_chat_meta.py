"""模拟 Open WebUI 的 'suggest follow-ups' 元请求，确认不会误走画图。"""
import json, time
from pathlib import Path
import httpx

ENDPOINT = "http://127.0.0.1:5005/v1/chat/completions"
TOKEN_FILE = Path(__file__).parent / "webtoapi" / "data" / "token.txt"
token = [s.strip() for s in TOKEN_FILE.read_text(encoding="utf-8").splitlines()
         if s.strip().startswith("eyJ")][-1]

meta_prompt = """### Task:
Suggest 3-5 relevant follow-up questions for the user based on the chat history.

### Guidelines:
- Only return questions in strict JSON format.

<chat_history>
USER: 画只柴犬
ASSISTANT: ![image](...signed-url...)
</chat_history>

### Output:
JSON format: { "follow_ups": ["q1", "q2", "q3"] }"""

body = {
    "model": "gpt-4o",
    "messages": [{"role": "user", "content": meta_prompt}],
    "stream": False,
}
t0 = time.time()
with httpx.Client(timeout=120.0) as c:
    r = c.post(
        ENDPOINT,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
        content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
    )
print(f"HTTP {r.status_code}  elapsed {time.time()-t0:.1f}s")
content = r.json()["choices"][0]["message"]["content"]
print(f"--- content ---\n{content}")
