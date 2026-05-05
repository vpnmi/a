import { marked } from 'marked';

const cases = [
  { label: "1. raw video tag (no wrap)", text: "\n\n<video>URL_A</video>\n\n" },
  { label: "2. div wrapped video", text: "\n\n<div><video>URL_B</video></div>\n\n" },
  { label: "3. video with src attr", text: "\n\n<video src=\"URL_C\"></video>\n\n" },
  { label: "4. div + video src", text: "\n\n<div><video src=\"URL_D\"></video></div>\n\n" },
  { label: "5. inline (no newlines)", text: "before <video>URL_E</video> after" },
  { label: "6. div wrap, no newlines", text: "before <div><video>URL_F</video></div> after" },
  { label: "7. realistic SSE - text + video", text: "已生成视频:\n\n<video>https://chat.tejiaapi.com/v1/files/video?id=test</video>\n\n请欣赏" },
];

for (const { label, text } of cases) {
  console.log("=".repeat(60));
  console.log(label);
  console.log("INPUT:", JSON.stringify(text));
  const tokens = marked.lexer(text);
  for (const t of tokens) {
    const out = { type: t.type };
    if (t.text) out.text = t.text.length > 100 ? t.text.slice(0, 100) + "..." : t.text;
    if (t.tokens) out.subtokens = t.tokens.map(st => ({ type: st.type, text: st.text?.slice(0, 60) }));
    console.log("  TOKEN:", JSON.stringify(out));
  }
}
