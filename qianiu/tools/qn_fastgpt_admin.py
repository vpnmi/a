"""FastGPT 后台管理模块 — 让 Claude / 其他工具能程式化管理 FastGPT App + 知识库。

混合两路:
  - **HTTP API**(走 OpenAPI key)— 数据集 / collection CRUD,数据 push 等
  - **Mongo 直写**(走 docker exec)— OpenAPI 不暴露的 admin 操作,
    比如改 App chatNode systemPrompt / 模型 / temperature 等

凭据从环境变量读,fallback 到本机已知默认值:
  FASTGPT_BASE      默认 http://localhost:3300
  FASTGPT_API_KEY   默认 sidebar config 里的 OpenAPI key
  FASTGPT_APP_ID    默认 '千牛客服 - 从玉旗舰店' 那个
  FASTGPT_DATASET   默认 dataset id
  FASTGPT_MONGO_*   默认 docker container 'fastgpt-mongo'

CLI 用法:
  python tools/qn_fastgpt_admin.py list-apps
  python tools/qn_fastgpt_admin.py get-prompt
  python tools/qn_fastgpt_admin.py set-prompt --content "@new_prompt.txt"
  python tools/qn_fastgpt_admin.py list-collections
  python tools/qn_fastgpt_admin.py create-collection --name "新 Q&A 库"
  python tools/qn_fastgpt_admin.py delete-collection --id 69f4xxx
  python tools/qn_fastgpt_admin.py push-qa --collection 69f4xxx --data '[{"q":"...","a":"..."}]'
  python tools/qn_fastgpt_admin.py set-model --model "Qwen/Qwen3-VL-235B-Instruct"
  python tools/qn_fastgpt_admin.py get-app-config            # 完整配置 JSON

库用法:
  from qn_fastgpt_admin import set_app_system_prompt, push_qa, list_collections
  set_app_system_prompt("你是XXX的客服...", app_id=APP_ID)
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

# ============== 配置 ==============

DEFAULT_BASE   = os.environ.get("FASTGPT_BASE",   "http://localhost:3300")
DEFAULT_KEY    = os.environ.get("FASTGPT_API_KEY",
    "fastgpt-aIbqPAERZcjlwNiCt7bKMOlMR0rSQz53PzuR186AsfFVKVfbpfD3f757t")
DEFAULT_APP_ID    = os.environ.get("FASTGPT_APP_ID",    "69f342a5de113837cf0f5439")
DEFAULT_DATASET   = os.environ.get("FASTGPT_DATASET",   "69f352d6de113837cf0f6abc")
DEFAULT_COLL_HUMAN = os.environ.get("FASTGPT_COLL_HUMAN", "69f4bc7be4567e202e77805c")  # 人工标准答案库

MONGO_CONTAINER = os.environ.get("FASTGPT_MONGO_CONTAINER", "fastgpt-mongo")
MONGO_USER      = os.environ.get("FASTGPT_MONGO_USER",      "myusername")
MONGO_PASS      = os.environ.get("FASTGPT_MONGO_PASS",      "mypassword")
MONGO_DB        = os.environ.get("FASTGPT_MONGO_DB",        "fastgpt")
MONGO_AUTH_DB   = os.environ.get("FASTGPT_MONGO_AUTH_DB",   "admin")


# ============== 底层调用 ==============

def _http(method: str, path: str, payload: dict | None = None,
            base: str = DEFAULT_BASE, key: str = DEFAULT_KEY,
            timeout: int = 30) -> dict:
    """HTTP 调 FastGPT OpenAPI。"""
    body = json.dumps(payload, ensure_ascii=False).encode() if payload else None
    req = urllib.request.Request(
        f"{base}{path}", data=body, method=method,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            # Cloudflare 默认 challenge "Python-urllib" UA,换成浏览器风
            "User-Agent": "Mozilla/5.0 (compatible; qn-fastgpt-admin/1.0)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {"error": f"HTTP {e.code}", "detail": str(e)}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def _mongo_eval(js: str, *, timeout: int = 60) -> str:
    """docker exec 跑 mongo eval。返回 stdout。

    设 FASTGPT_VIA_SSH=1 时改走 tools/_remote.py — 在远端 ssh 主机上跑同样的
    docker exec。要求 REMOTE_PASS / REMOTE_HOST / REMOTE_USER 环境变量已设。
    """
    docker_cmd = [
        "docker", "exec", MONGO_CONTAINER, "mongo", "--quiet",
        "-u", MONGO_USER, "-p", MONGO_PASS,
        "--authenticationDatabase", MONGO_AUTH_DB, MONGO_DB,
        "--eval", js,
    ]
    if os.environ.get("FASTGPT_VIA_SSH"):
        # 远端模式:把 docker exec 串成一行,扔给 _remote.py
        remote_inner = " ".join(shlex.quote(c) for c in docker_cmd)
        here = os.path.dirname(os.path.abspath(__file__))
        cmd = [sys.executable, os.path.join(here, "_remote.py"),
               "exec", remote_inner]
    else:
        cmd = docker_cmd
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                            encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return f"__ERR__: rc={r.returncode} stderr={r.stderr.strip()}"
        return r.stdout.strip()
    except Exception as e:
        return f"__ERR__: {type(e).__name__}: {e}"


def _quote_js(s: str) -> str:
    """把字符串转义成 JS 单引号字符串字面量。"""
    return ("'" + s.replace("\\", "\\\\")
                  .replace("'", "\\'")
                  .replace("\r", "")
                  .replace("\n", "\\n") + "'")


# ============== 高级 API:App 管理 ==============

def list_apps() -> list[dict]:
    """列出所有 App(走 mongo,因为 OpenAPI 不暴露 list-apps)。"""
    js = (
        "var r = db.apps.find({}, "
        "{name:1, _id:1, type:1, intro:1, avatar:1}).toArray(); "
        "print(JSON.stringify(r));"
    )
    out = _mongo_eval(js)
    if out.startswith("__ERR__"):
        return [{"error": out}]
    try:
        items = json.loads(out)
        # ObjectId 转字符串
        for it in items:
            if isinstance(it.get("_id"), dict) and "$oid" in it["_id"]:
                it["_id"] = it["_id"]["$oid"]
        return items
    except Exception as e:
        return [{"error": f"parse: {e}", "raw": out[:500]}]


def get_app_config(app_id: str = DEFAULT_APP_ID) -> dict:
    """读 App 完整配置(主要看 modules → chatNode 配置)。"""
    js = (
        f"var a = db.apps.findOne({{_id: ObjectId('{app_id}')}}, "
        f"{{name:1, _id:1, modules:1, edges:1, type:1}}); "
        f"print(JSON.stringify(a));"
    )
    out = _mongo_eval(js)
    if out.startswith("__ERR__") or out == "null":
        return {"error": out or "not found"}
    try: return json.loads(out)
    except Exception as e:
        return {"error": f"parse: {e}", "raw": out[:500]}


def get_app_system_prompt(app_id: str = DEFAULT_APP_ID) -> str:
    """读 chatNode systemPrompt 字符串。"""
    js = f"""
    var a = db.apps.findOne({{_id: ObjectId('{app_id}')}});
    if (!a) {{ print('__NULL__'); }} else {{
      var ch = a.modules.find(m => m.flowNodeType === 'chatNode');
      if (!ch) {{ print('__NO_CHATNODE__'); }} else {{
        var sp = ch.inputs.find(i => i.key === 'systemPrompt');
        print(sp ? sp.value : '__NO_PROMPT__');
      }}
    }}
    """
    out = _mongo_eval(js)
    return out


def set_app_system_prompt(prompt: str, app_id: str = DEFAULT_APP_ID) -> bool:
    """更新 chatNode systemPrompt。返回 True 如果 modifiedCount=1。"""
    js = (
        f"var r = db.apps.updateOne("
        f"  {{_id: ObjectId('{app_id}')}},"
        f"  {{$set: {{'modules.$[m].inputs.$[i].value': {_quote_js(prompt)}}}}},"
        f"  {{arrayFilters: ["
        f"    {{'m.flowNodeType':'chatNode'}},"
        f"    {{'i.key':'systemPrompt'}}"
        f"  ]}}"
        f"); print('matched=' + r.matchedCount + ' modified=' + r.modifiedCount);"
    )
    out = _mongo_eval(js)
    return "modified=1" in out


def set_app_model(model: str, app_id: str = DEFAULT_APP_ID) -> bool:
    """更新 chatNode 用的 LLM 模型(如 'Qwen/Qwen3-VL-235B-Instruct')。"""
    js = (
        f"var r = db.apps.updateOne("
        f"  {{_id: ObjectId('{app_id}')}},"
        f"  {{$set: {{'modules.$[m].inputs.$[i].value': {_quote_js(model)}}}}},"
        f"  {{arrayFilters: ["
        f"    {{'m.flowNodeType':'chatNode'}},"
        f"    {{'i.key':'model'}}"
        f"  ]}}"
        f"); print('matched=' + r.matchedCount + ' modified=' + r.modifiedCount);"
    )
    out = _mongo_eval(js)
    return "modified=1" in out


def set_app_chat_param(key: str, value, app_id: str = DEFAULT_APP_ID) -> bool:
    """通用:改 chatNode 的某个 input 的 value(temperature / maxToken / aiChatVision 等)。"""
    if isinstance(value, bool):
        v_js = "true" if value else "false"
    elif isinstance(value, (int, float)):
        v_js = str(value)
    else:
        v_js = _quote_js(str(value))
    js = (
        f"var r = db.apps.updateOne("
        f"  {{_id: ObjectId('{app_id}')}},"
        f"  {{$set: {{'modules.$[m].inputs.$[i].value': {v_js}}}}},"
        f"  {{arrayFilters: ["
        f"    {{'m.flowNodeType':'chatNode'}},"
        f"    {{'i.key':{_quote_js(key)}}}"
        f"  ]}}"
        f"); print('matched=' + r.matchedCount + ' modified=' + r.modifiedCount);"
    )
    out = _mongo_eval(js)
    return "modified=1" in out


# ============== 通用节点参数(任意 flowNodeType,任意 input key) ==============

def get_node_config(app_id: str = DEFAULT_APP_ID,
                      node_type: str = "chatNode") -> dict:
    """读 App 里指定 flowNodeType 节点的完整 inputs 配置(用于 debug / 看可改字段)。"""
    js = (
        f'var a = db.apps.findOne({{_id: ObjectId("{app_id}")}}); '
        f'var n = a.modules.filter(function(m){{return m.flowNodeType==="{node_type}";}})[0]; '
        f'if (!n) {{ print("__NOT_FOUND__"); }} else {{ '
        f'var info = {{}}; n.inputs.forEach(function(i){{info[i.key]=i.value;}}); '
        f'print(JSON.stringify(info)); }}'
    )
    out = _mongo_eval(js)
    if out.startswith("__"): return {"error": out}
    try: return json.loads(out)
    except Exception as e: return {"error": str(e), "raw": out[:500]}


def set_node_param(node_type: str, key: str, value,
                     app_id: str = DEFAULT_APP_ID) -> bool:
    """通用:改 App 里 flowNodeType=node_type 节点的 input.key 的 value。
       支持任何节点(chatNode / datasetSearchNode / workflowStart / 等)
       支持任何值类型(str / int / float / bool / list / dict)。"""
    if isinstance(value, bool):
        v_js = "true" if value else "false"
    elif isinstance(value, (int, float)):
        v_js = str(value)
    elif isinstance(value, (list, dict)):
        v_js = json.dumps(value, ensure_ascii=False)
    else:
        v_js = _quote_js(str(value))
    js = (
        f"var r = db.apps.updateOne("
        f"  {{_id: ObjectId('{app_id}')}},"
        f"  {{$set: {{'modules.$[m].inputs.$[i].value': {v_js}}}}},"
        f"  {{arrayFilters: ["
        f"    {{'m.flowNodeType':{_quote_js(node_type)}}},"
        f"    {{'i.key':{_quote_js(key)}}}"
        f"  ]}}"
        f"); print('matched=' + r.matchedCount + ' modified=' + r.modifiedCount);"
    )
    out = _mongo_eval(js)
    return "modified=1" in out


# ============== 高级 API:Dataset(知识库)管理 ==============

def list_datasets() -> list[dict]:
    """列所有 dataset(走 OpenAPI)。"""
    r = _http("POST", "/api/core/dataset/list", {})
    if "error" in r:
        return [r]
    return [{
        "_id": d.get("_id"),
        "name": d.get("name"),
        "intro": d.get("intro"),
        "type": d.get("type"),
        "vectorModel": (d.get("vectorModel") or {}).get("model"),
    } for d in (r.get("data") or [])]


def create_dataset(name: str, *, intro: str = "",
                     vector_model: str = "BAAI/bge-m3",
                     agent_model: str = "deepseek-chat",
                     dataset_type: str = "dataset") -> dict:
    """创建新 dataset。返回 {datasetId, ...} 或 error。"""
    return _http("POST", "/api/core/dataset/create", {
        "name": name,
        "intro": intro,
        "type": dataset_type,
        "vectorModel": vector_model,
        "agentModel": agent_model,
    })


def delete_dataset(dataset_id: str) -> dict:
    """删 dataset(连带删除所有 collection / data,**不可恢复**)。"""
    return _http("DELETE", f"/api/core/dataset/delete?id={dataset_id}")


def update_dataset(dataset_id: str, *, name: str | None = None,
                     intro: str | None = None) -> dict:
    """改 dataset 名字 / 描述。"""
    body = {"id": dataset_id}
    if name is not None:  body["name"] = name
    if intro is not None: body["intro"] = intro
    return _http("PUT", "/api/core/dataset/update", body)


# ============== 高级 API:知识库 collection / 数据 管理 ==============

def list_collections(dataset_id: str = DEFAULT_DATASET,
                       parent_id: str | None = None,
                       page_size: int = 100) -> list[dict]:
    """列 dataset 下指定 parent 下的 collection(folder + file)。

    parent_id=None  → 根目录(默认)
    parent_id=<id>  → 该 folder 下
    """
    # FastGPT 要 parentId 字段必填,根目录传 null
    body = {"datasetId": dataset_id, "pageNum": 1, "pageSize": page_size,
            "searchText": "", "parentId": parent_id}
    r = _http("POST", "/api/core/dataset/collection/list", body)
    if "error" in r:
        return [r]
    d = r.get("data") or {}
    items = d.get("data") or d.get("list") or []
    return [{
        "_id": it.get("_id"),
        "name": it.get("name"),
        "type": it.get("type"),
        "parentId": it.get("parentId"),
        "dataAmount": it.get("dataAmount"),
        "createTime": it.get("createTime"),
    } for it in items]


def list_collections_recursive(dataset_id: str = DEFAULT_DATASET) -> list[dict]:
    """递归列所有 collection,平铺成 list,每条带 path 字段(/根/folder/file)。
    单层分页 100 条上限(FastGPT 限制),多于 100 自动翻页。
    """
    out = []
    def walk(parent_id, path_parts):
        page_num = 1
        while True:
            body = {"datasetId": dataset_id, "pageNum": page_num, "pageSize": 100,
                    "searchText": "", "parentId": parent_id}
            r = _http("POST", "/api/core/dataset/collection/list", body)
            if "error" in r:
                break
            d = r.get("data") or {}
            items = d.get("data") or d.get("list") or []
            if not items:
                break
            for it in items:
                if not isinstance(it, dict): continue
                cur_path = path_parts + [it.get("name", "?")]
                it_with_path = {**it, "path": "/" + "/".join(cur_path)}
                out.append(it_with_path)
                if it.get("type") == "folder":
                    walk(it["_id"], cur_path)
            if len(items) < 100:
                break
            page_num += 1
    walk(None, [])
    return out


def find_or_create_folder(name: str, *,
                            dataset_id: str = DEFAULT_DATASET,
                            parent_id: str | None = None) -> str:
    """找到或创建 folder,返回 folder 的 _id。

    在指定 parent 下精确名称匹配,不存在则建。
    """
    siblings = list_collections(dataset_id, parent_id=parent_id, page_size=100)
    for it in siblings:
        if "error" in it: continue
        if it.get("type") == "folder" and it.get("name") == name:
            return it["_id"]
    # 不存在 → 建
    body = {"datasetId": dataset_id, "name": name, "type": "folder"}
    if parent_id is not None:
        body["parentId"] = parent_id
    r = _http("POST", "/api/core/dataset/collection/create", body)
    if "error" in r:
        raise RuntimeError(f"create folder fail: {r}")
    cid = (r.get("data") or {}).get("collectionId") or r.get("data") or ""
    if isinstance(cid, dict):
        cid = cid.get("collectionId") or cid.get("_id")
    if not cid:
        raise RuntimeError(f"create folder no id: {r}")
    return cid


def create_collection(name: str, *, dataset_id: str = DEFAULT_DATASET,
                        parent_id: str | None = None,
                        text: str = "", training_type: str = "chunk",
                        chunk_size: int = 512) -> dict:
    """新建 text 类型 collection。可指定 parent_id 放进 folder。返回 {collectionId, ...}。"""
    body = {
        "datasetId": dataset_id,
        "name": name,
        "text": text or f"# {name}\n",
        "trainingType": training_type,
        "chunkSize": chunk_size,
    }
    if parent_id is not None:
        body["parentId"] = parent_id
    return _http("POST", "/api/core/dataset/collection/create/text", body)


def delete_collection(coll_id: str) -> dict:
    """删 collection(及其下所有 data)。

    注意:FastGPT 的 DELETE 接口要求带空 object body {},否则 zod 校验失败。
    """
    return _http("DELETE", f"/api/core/dataset/collection/delete?id={coll_id}",
                  payload={})


def read_collection_text(coll_id: str, *, max_chunks: int = 50) -> str:
    """读 collection 全部 chunk,按顺序拼成完整文本(用于回写时保留用户自定义段落)。

    返回 chunk 的 q 字段拼接(默认 chunk 模式下 q 即为原文片段)。多 chunk 用 \\n\\n 拼接。
    """
    out_parts = []
    page_num = 1
    while page_num * 100 <= max_chunks * 2:   # 安全上限
        body = {"collectionId": coll_id, "pageNum": page_num, "pageSize": 100,
                "searchText": ""}
        r = _http("POST", "/api/core/dataset/data/list", body)
        if "error" in r:
            break
        d = r.get("data") or {}
        items = d.get("list") or d.get("data") or []
        if not items: break
        for it in items:
            q = it.get("q") or ""
            a = it.get("a") or ""
            # chunk 模式下只用 q;qa 模式下 q+a 都是有效内容
            if q: out_parts.append(q)
            if a and a != q: out_parts.append(a)
        if len(items) < 100: break
        page_num += 1
    return "\n\n".join(out_parts)


def list_collection_data(coll_id: str, page_size: int = 50) -> list[dict]:
    """列 collection 里所有 Q&A data。"""
    r = _http("POST", "/api/core/dataset/data/list", {
        "collectionId": coll_id, "pageNum": 1, "pageSize": page_size, "searchText": "",
    })
    if "error" in r:
        return [r]
    d = r.get("data") or {}
    items = d.get("list") or d.get("data") or []
    return [{
        "_id": it.get("_id"),
        "q": (it.get("q") or "")[:80],
        "a": (it.get("a") or "")[:120],
    } for it in items]


def push_qa(coll_id: str, qa_list: list[dict],
              training_type: str = "qa") -> dict:
    """推 Q&A 对到 collection。qa_list = [{q:..., a:...}, ...]"""
    return _http("POST", "/api/core/dataset/data/pushData", {
        "collectionId": coll_id,
        "trainingType": training_type,
        "data": qa_list,
    })


def delete_data(data_id: str) -> dict:
    """删单条 Q&A data。"""
    return _http("DELETE", f"/api/core/dataset/data/delete?id={data_id}")


# ============== CLI ==============

def _parse_cli_value(v: str):
    """命令行 --value 字符串智能解析:bool / 数字 / JSON 对象 / 字符串。"""
    if v.lower() == "true":  return True
    if v.lower() == "false": return False
    try: return int(v)
    except ValueError: pass
    try: return float(v)
    except ValueError: pass
    if v.startswith("[") or v.startswith("{"):
        try: return json.loads(v)
        except Exception: pass
    return v




def _cli_main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="qn_fastgpt_admin", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-apps", help="列出所有 App")

    sp = sub.add_parser("get-app-config", help="读 App 完整配置")
    sp.add_argument("--app", default=DEFAULT_APP_ID)

    sp = sub.add_parser("get-prompt", help="读 chatNode systemPrompt")
    sp.add_argument("--app", default=DEFAULT_APP_ID)

    sp = sub.add_parser("set-prompt", help="改 chatNode systemPrompt")
    sp.add_argument("--app", default=DEFAULT_APP_ID)
    sp.add_argument("--content", required=True,
                     help="新 prompt(字面字符串,或 @file.txt 从文件读)")

    sp = sub.add_parser("set-model", help="改 chatNode LLM 模型")
    sp.add_argument("--app", default=DEFAULT_APP_ID)
    sp.add_argument("--model", required=True)

    sp = sub.add_parser("set-param", help="改 chatNode 任意 input 字段(temperature/maxToken/aiChatVision/etc)")
    sp.add_argument("--app", default=DEFAULT_APP_ID)
    sp.add_argument("--key", required=True)
    sp.add_argument("--value", required=True, help="字符串/数字/bool(true|false)")

    sp = sub.add_parser("get-node", help="读 App 任意节点的 inputs 配置")
    sp.add_argument("--app", default=DEFAULT_APP_ID)
    sp.add_argument("--node", default="chatNode",
                     help="flowNodeType:chatNode / datasetSearchNode / workflowStart / 等")

    sp = sub.add_parser("set-node-param", help="改 App 任意节点任意 input(通用)")
    sp.add_argument("--app", default=DEFAULT_APP_ID)
    sp.add_argument("--node", required=True)
    sp.add_argument("--key", required=True)
    sp.add_argument("--value", required=True, help="支持 str/int/float/bool/JSON 数组对象")

    sub.add_parser("list-datasets", help="列所有 dataset(知识库)")

    sp = sub.add_parser("create-dataset")
    sp.add_argument("--name", required=True)
    sp.add_argument("--intro", default="")
    sp.add_argument("--vector-model", default="BAAI/bge-m3")
    sp.add_argument("--agent-model", default="deepseek-chat")

    sp = sub.add_parser("delete-dataset")
    sp.add_argument("--id", required=True)

    sp = sub.add_parser("update-dataset")
    sp.add_argument("--id", required=True)
    sp.add_argument("--name", default=None)
    sp.add_argument("--intro", default=None)

    sp = sub.add_parser("list-collections", help="列 dataset 下所有 collection")
    sp.add_argument("--dataset", default=DEFAULT_DATASET)

    sp = sub.add_parser("create-collection")
    sp.add_argument("--dataset", default=DEFAULT_DATASET)
    sp.add_argument("--name", required=True)
    sp.add_argument("--text", default="")

    sp = sub.add_parser("delete-collection")
    sp.add_argument("--id", required=True)

    sp = sub.add_parser("list-data", help="列 collection 下所有 Q&A")
    sp.add_argument("--collection", required=True)

    sp = sub.add_parser("push-qa")
    sp.add_argument("--collection", required=True)
    sp.add_argument("--data", required=True, help='JSON: [{"q":"...","a":"..."}, ...]')

    sp = sub.add_parser("delete-data")
    sp.add_argument("--id", required=True)

    args = ap.parse_args()
    out = None

    if args.cmd == "list-apps":
        out = list_apps()
    elif args.cmd == "get-app-config":
        out = get_app_config(args.app)
    elif args.cmd == "get-prompt":
        out = get_app_system_prompt(args.app)
    elif args.cmd == "set-prompt":
        content = args.content
        if content.startswith("@"):
            with open(content[1:], encoding="utf-8") as f:
                content = f.read()
        ok = set_app_system_prompt(content, args.app)
        out = "OK" if ok else "FAIL"
    elif args.cmd == "set-model":
        out = "OK" if set_app_model(args.model, args.app) else "FAIL"
    elif args.cmd == "set-param":
        out = "OK" if set_app_chat_param(args.key, _parse_cli_value(args.value), args.app) else "FAIL"
    elif args.cmd == "get-node":
        out = get_node_config(args.app, args.node)
    elif args.cmd == "set-node-param":
        out = "OK" if set_node_param(args.node, args.key, _parse_cli_value(args.value), args.app) else "FAIL"
    elif args.cmd == "list-datasets":
        out = list_datasets()
    elif args.cmd == "create-dataset":
        out = create_dataset(args.name, intro=args.intro,
                              vector_model=args.vector_model,
                              agent_model=args.agent_model)
    elif args.cmd == "delete-dataset":
        out = delete_dataset(args.id)
    elif args.cmd == "update-dataset":
        out = update_dataset(args.id, name=args.name, intro=args.intro)
    elif args.cmd == "list-collections":
        out = list_collections(args.dataset)
    elif args.cmd == "create-collection":
        out = create_collection(args.name, dataset_id=args.dataset, text=args.text)
    elif args.cmd == "delete-collection":
        out = delete_collection(args.id)
    elif args.cmd == "list-data":
        out = list_collection_data(args.collection)
    elif args.cmd == "push-qa":
        qa = json.loads(args.data)
        out = push_qa(args.collection, qa)
    elif args.cmd == "delete-data":
        out = delete_data(args.id)

    if isinstance(out, (list, dict)):
        print(json.dumps(out, ensure_ascii=False, indent=2)[:5000])
    else:
        print(out)


if __name__ == "__main__":
    _cli_main()
