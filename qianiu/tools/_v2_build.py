"""把现有 simple App 复制成 advanced 工作流 v2(图文分流)。

设计:
  workflowStart ─┬─► [QwenVL chatNode "看图"]   ─┐
                 ├─► [datasetSearchNode "查 KB"]─┼─► [DeepSeek chatNode "答客户"]
                 └─────────────────────────────  ┘

QwenVL 始终运行(简化结构,不用 code 节点条件),系统 prompt 让它在无图时
输出 "NO_IMAGE" 短字符串,DeepSeek 看到 NO_IMAGE 视作纯文本。

调用方法:
  python tools/_v2_build.py dump-source        # 把现有 simple App 落盘到 _v2_source.json
  python tools/_v2_build.py build              # 基于 source 生成 v2 doc 到 _v2_doc.json
  python tools/_v2_build.py insert             # 把 _v2_doc.json 写入 mongo(新 _id)
  python tools/_v2_build.py verify             # 拉新 App 验证
"""
from __future__ import annotations
import json, os, sys, copy, secrets
from pathlib import Path

HERE = Path(__file__).parent
SOURCE_FILE = HERE / "_v2_source.json"
DOC_FILE    = HERE / "_v2_doc.json"
NEW_NAME    = "千牛客服 - 从玉旗舰店 v2(图文分流)"

sys.path.insert(0, str(HERE))
import qn_fastgpt_admin as adm


def _new_objectid() -> str:
    """生成 24 字符 16 进制 ObjectId(mongo 兼容)。"""
    import time
    ts = int(time.time()).to_bytes(4, "big").hex()
    rest = secrets.token_hex(8)
    return ts + rest


def _new_node_id() -> str:
    return secrets.token_hex(6)


# ============================================================================
# v2 设计:Qwen 看图 prompt + DeepSeek 答客户 prompt
# ============================================================================

QWEN_PROMPT = """你是图片描述助手,服务于淘宝客服。

任务:用 ≤120 字描述买家发的图片实际内容,作为客服参考。

描述重点:
- 屏幕截图(订单/退款/物流)→ 描述页面状态、金额、订单号、物流节点
- 商品图(衣服/物件)→ 款式、颜色、有无瑕疵
- 文字图(尺码标/快递单)→ 直接读出关键字段
- 表情包/无关图 → 输出"非业务图片(简述)"

【特殊规则】如果买家本轮没有附图(即 fileUrlList 为空),你只输出英文标记 NO_IMAGE,不要任何其它文字。

只输出描述,不要客服话术。"""

DEEPSEEK_PROMPT = """你是「ai产品服务旗舰店」的资深淘宝客服。

【规则】
- 语气热情专业,回复简洁(≤80字)
- 不知道的事直接说"亲我帮您核实下",不要编造
- 推荐商品时,在末尾加 [ACTION:invite_order:item=<item_id>,sku=<sku名>]
- 禁止 markdown,emoji ≤1 个/句

【输入约定】
- 用户消息会拼成: [图片内容] xxx [/图片内容]\\n买家原话:yyy
- 如果"图片内容"标记是 NO_IMAGE,表示买家没发图,直接按"买家原话"回复即可,不要提"图片"二字
- 如果"图片内容"有实际描述,把它当成已知事实,综合"买家原话"一起回答

【输出格式】
直接给买家回复,不要解释你在做什么。"""


# ============================================================================

def cmd_dump_source():
    """从 mongo 拉现有 simple App 完整文档。"""
    d = adm.get_app_config()
    if "error" in d:
        print(f"FAIL: {d['error']}", file=sys.stderr); sys.exit(1)
    SOURCE_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {SOURCE_FILE} ({SOURCE_FILE.stat().st_size} B)")
    print(f"type={d['type']}  modules={len(d['modules'])}  edges={len(d.get('edges', []))}")


def cmd_build():
    """基于 source 生成 v2 advanced doc。"""
    src = json.loads(SOURCE_FILE.read_text(encoding="utf-8"))
    if src["type"] != "simple":
        print("source app must be simple type", file=sys.stderr); sys.exit(1)

    # 找几个关键 node
    chat_node      = next(m for m in src["modules"] if m["flowNodeType"] == "chatNode")
    dataset_node   = next(m for m in src["modules"] if m["flowNodeType"] == "datasetSearchNode")
    start_node     = next(m for m in src["modules"] if m["flowNodeType"] == "workflowStart")
    user_guide     = next(m for m in src["modules"] if m["flowNodeType"] == "userGuide")

    chat_id    = chat_node["nodeId"]       # 7BdojPlukIQw  ← 这个会变成 DeepSeek 节点
    dataset_id = dataset_node["nodeId"]    # iKBoX2vIzETU
    start_id   = start_node["nodeId"]      # workflowStartNodeId

    # 新增 Qwen-VL 节点(从 chat_node 深拷贝,改 id/位置/prompt/model)
    qwen = copy.deepcopy(chat_node)
    qwen_id = _new_node_id()
    qwen["nodeId"] = qwen_id
    qwen["name"] = "Qwen 看图"
    qwen["intro"] = "图片描述(无图时输出 NO_IMAGE)"
    qwen["position"] = {"x": 1100, "y": 200}
    # 改 inputs:model / systemPrompt / maxToken / history / quoteQA / userChatInput / fileUrlList
    for inp in qwen["inputs"]:
        k = inp.get("key")
        if k == "model":         inp["value"] = "Qwen/Qwen3-VL-32B-Instruct"
        elif k == "systemPrompt":inp["value"] = QWEN_PROMPT
        elif k == "maxToken":    inp["value"] = 200
        elif k == "history":     inp["value"] = 0
        elif k == "temperature": inp["value"] = 0.3
        elif k == "userChatInput": inp["value"] = [start_id, "userChatInput"]
        elif k == "quoteQA":     inp["value"] = []   # Qwen 不需 KB
        elif k == "fileUrlList": inp["value"] = [[start_id, "userFiles"]]
        elif k == "aiChatVision": inp["value"] = True
        elif k == "aiChatReasoning": inp["value"] = False

    # 改 chat_node 成 DeepSeek 答客户
    deepseek = copy.deepcopy(chat_node)
    deepseek["name"] = "DeepSeek 答客户"
    deepseek["intro"] = "最终回复给客户"
    deepseek["position"] = {"x": 1900, "y": -100}
    for inp in deepseek["inputs"]:
        k = inp.get("key")
        if k == "model":         inp["value"] = "deepseek-chat"
        elif k == "systemPrompt":inp["value"] = DEEPSEEK_PROMPT
        elif k == "maxToken":    inp["value"] = 400
        elif k == "history":     inp["value"] = 8
        elif k == "temperature": inp["value"] = 0.7
        elif k == "userChatInput":
            # 拼模板:把 Qwen 描述 + 买家原话拼成一段
            inp["value"] = (
                "[图片内容] {{$" + qwen_id + ".answerText$}} [/图片内容]\n"
                "买家原话:{{$" + start_id + ".userChatInput$}}"
            )
            # 切掉对默认 reference 的依赖,改用文本模板
            if inp.get("renderTypeList") and "reference" in inp["renderTypeList"]:
                # 保持 reference + textarea 可选,但 value 直接是 string
                pass
        elif k == "quoteQA":     inp["value"] = [dataset_id, "quoteQA"]
        elif k == "fileUrlList": inp["value"] = []   # DeepSeek 不收图
        elif k == "aiChatVision": inp["value"] = False
        elif k == "aiChatReasoning": inp["value"] = False

    # 让 datasetSearch 还指 userChatInput
    for inp in dataset_node["inputs"]:
        if inp.get("key") == "userChatInput":
            inp["value"] = [start_id, "userChatInput"]

    # 重新整 modules + edges
    new_modules = [user_guide, start_node, qwen, dataset_node, deepseek]
    new_edges = [
        # workflowStart → Qwen
        {"source": start_id, "target": qwen_id,
         "sourceHandle": f"{start_id}-source-right",
         "targetHandle": f"{qwen_id}-target-left"},
        # workflowStart → datasetSearch
        {"source": start_id, "target": dataset_id,
         "sourceHandle": f"{start_id}-source-right",
         "targetHandle": f"{dataset_id}-target-left"},
        # Qwen → DeepSeek
        {"source": qwen_id, "target": chat_node["nodeId"],
         "sourceHandle": f"{qwen_id}-source-right",
         "targetHandle": f"{chat_node['nodeId']}-target-left"},
        # datasetSearch → DeepSeek
        {"source": dataset_id, "target": chat_node["nodeId"],
         "sourceHandle": f"{dataset_id}-source-right",
         "targetHandle": f"{chat_node['nodeId']}-target-left"},
    ]

    new_doc = {
        "_id": {"$oid": _new_objectid()},
        "name": NEW_NAME,
        "type": "advanced",
        "modules": new_modules,
        "edges": new_edges,
    }
    DOC_FILE.write_text(json.dumps(new_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {DOC_FILE} ({DOC_FILE.stat().st_size} B)")
    print(f"new App _id: {new_doc['_id']['$oid']}")
    print(f"  qwen_id    = {qwen_id}")
    print(f"  deepseek_id= {chat_node['nodeId']}")
    print(f"  dataset_id = {dataset_id}")


def cmd_insert():
    """服务端深克隆 simple App + 替换 modules/edges,保留 chatConfig/version/pluginData 等所有元数据。"""
    if not DOC_FILE.exists():
        print("run `build` first", file=sys.stderr); sys.exit(1)
    doc = json.loads(DOC_FILE.read_text(encoding="utf-8"))

    # 服务端 JS:读 simple App,删 _id/timestamps,改 name/type/modules/edges,insertOne
    js_blob = (
        "var src = db.apps.findOne({_id: ObjectId('69f342a5de113837cf0f5439')});\n"
        "if (!src) { print('SOURCE_NOT_FOUND'); quit(1); }\n"
        # 先删掉同 _id 的旧 v2(防重跑)
        f"db.apps.deleteOne({{_id: ObjectId('{doc['_id']['$oid']}')}});\n"
        "delete src._id;\n"
        "delete src.updateTime;\n"
        "delete src.__v;\n"
        f"src._id = ObjectId('{doc['_id']['$oid']}');\n"
        f"src.name = {json.dumps(doc['name'], ensure_ascii=False)};\n"
        "src.type = 'advanced';\n"
        "src.intro = 'v2 图文分流:Qwen-VL 看图 → DeepSeek 答客户';\n"
        # 用我们生成的新 modules/edges 替换
        "src.modules = " + json.dumps(doc["modules"], ensure_ascii=False) + ";\n"
        "src.edges = "   + json.dumps(doc["edges"], ensure_ascii=False)   + ";\n"
        "src.updateTime = new Date();\n"
        "var r = db.apps.insertOne(src);\n"
        "print('INSERTED=' + r.insertedId);\n"
    )
    local_js = HERE / "_v2_insert.js"
    local_js.write_text(js_blob, encoding="utf-8")
    print(f"wrote local {local_js} ({len(js_blob)} B)")

    import subprocess
    rc = subprocess.run(
        [sys.executable, str(HERE / "_remote.py"), "put",
         str(local_js), "/tmp/_v2_insert.js"],
        capture_output=True, encoding="utf-8")
    if rc.returncode != 0:
        print(f"SFTP fail: {rc.stderr}", file=sys.stderr); sys.exit(1)
    print("SFTP put OK")

    inner = (
        "docker cp /tmp/_v2_insert.js fastgpt-mongo:/tmp/_v2_insert.js && "
        "docker exec fastgpt-mongo mongo --quiet "
        f"-u {adm.MONGO_USER} -p {adm.MONGO_PASS} "
        f"--authenticationDatabase {adm.MONGO_AUTH_DB} {adm.MONGO_DB} "
        "--eval 'load(\"/tmp/_v2_insert.js\")'"
    )
    rc = subprocess.run(
        [sys.executable, str(HERE / "_remote.py"), "exec", inner],
        capture_output=True, encoding="utf-8")
    print("remote stdout:", (rc.stdout or "").strip()[-500:])
    print("remote stderr:", (rc.stderr or "").strip()[-500:])
    print("rc:", rc.returncode)


def cmd_publish_version():
    """补一条 app_versions 记录(编辑器从这读节点,不是 app.modules)。"""
    if not DOC_FILE.exists():
        print("run `build` first", file=sys.stderr); sys.exit(1)
    doc = json.loads(DOC_FILE.read_text(encoding="utf-8"))
    new_app_id = doc["_id"]["$oid"]

    js_blob = (
        f"var app = db.apps.findOne({{_id: ObjectId('{new_app_id}')}});\n"
        "if (!app) { print('APP_NOT_FOUND'); quit(1); }\n"
        # 删掉重复的 v2 version(防重跑)
        f"db.app_versions.deleteMany({{appId: ObjectId('{new_app_id}')}});\n"
        "var ver = {\n"
        f"  appId: ObjectId('{new_app_id}'),\n"
        "  tmbId: app.tmbId,\n"
        "  isAutoSave: false,\n"
        "  isPublish: true,\n"
        "  versionName: 'v2 init publish',\n"
        "  time: new Date(),\n"
        "  chatConfig: app.chatConfig,\n"
        "  nodes: " + json.dumps(doc["modules"], ensure_ascii=False) + ",\n"
        "  edges: " + json.dumps(doc["edges"], ensure_ascii=False) + "\n"
        "};\n"
        "var r = db.app_versions.insertOne(ver);\n"
        "print('VERSION_INSERTED=' + r.insertedId);\n"
    )
    local_js = HERE / "_v2_publish.js"
    local_js.write_text(js_blob, encoding="utf-8")
    print(f"wrote {local_js} ({len(js_blob)} B)")

    import subprocess
    rc = subprocess.run(
        [sys.executable, str(HERE / "_remote.py"), "put",
         str(local_js), "/tmp/_v2_publish.js"],
        capture_output=True, encoding="utf-8")
    if rc.returncode != 0:
        print(f"SFTP fail: {rc.stderr}", file=sys.stderr); sys.exit(1)
    print("SFTP put OK")

    inner = (
        "docker cp /tmp/_v2_publish.js fastgpt-mongo:/tmp/_v2_publish.js && "
        "docker exec fastgpt-mongo mongo --quiet "
        f"-u {adm.MONGO_USER} -p {adm.MONGO_PASS} "
        f"--authenticationDatabase {adm.MONGO_AUTH_DB} {adm.MONGO_DB} "
        "--eval 'load(\"/tmp/_v2_publish.js\")'"
    )
    rc = subprocess.run(
        [sys.executable, str(HERE / "_remote.py"), "exec", inner],
        capture_output=True, encoding="utf-8")
    print("remote stdout:", (rc.stdout or "").strip()[-500:])
    print("rc:", rc.returncode)


def cmd_verify():
    """拉新 App 验证。"""
    if not DOC_FILE.exists():
        print("run `build` first", file=sys.stderr); sys.exit(1)
    doc = json.loads(DOC_FILE.read_text(encoding="utf-8"))
    new_id = doc["_id"]["$oid"]
    d = adm.get_app_config(app_id=new_id)
    if "error" in d:
        print(f"FAIL: {d['error']}"); sys.exit(1)
    print(f"name: {d['name']}")
    print(f"type: {d['type']}")
    print(f"modules: {len(d['modules'])}")
    for m in d["modules"]:
        print(f"  - {m['flowNodeType']}: id={m['nodeId']} name={m['name']}")
    print(f"edges: {len(d.get('edges',[]))}")


if __name__ == "__main__":
    cmds = {"dump-source":     cmd_dump_source,
            "build":           cmd_build,
            "insert":          cmd_insert,
            "publish-version": cmd_publish_version,
            "verify":          cmd_verify}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        print(__doc__); sys.exit(2)
    cmds[sys.argv[1]]()
