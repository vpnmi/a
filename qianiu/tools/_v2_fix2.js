// 强制修复 v2:
// 1) DeepSeek userChatInput → 引用 [start, userChatInput](当前还是模板字符串)
// 2) DeepSeek systemPrompt → 含 Qwen 引用模板的版本
// 3) 改 edges 为线性: start → Qwen → datasetSearch → DeepSeek(避免两条边冲到同一 handle)
// 同时:同步写入 apps.modules 和 app_versions.nodes/edges,并 print 验证结果

var V2_ID = ObjectId("69f5d618f05a95727ff294ab");
var DEEPSEEK = "7BdojPlukIQw";
var QWEN     = "9652fcfd7a2c";
var DATASET  = "iKBoX2vIzETU";
var START    = "workflowStartNodeId";

var NEW_SYS_PROMPT = (
"你是「ai产品服务旗舰店」的资深淘宝客服。\n\n" +
"【规则】\n" +
"- 语气热情专业,回复简洁(≤80字)\n" +
"- 不知道的事直接说\"亲我帮您核实下\",不要编造\n" +
"- 推荐商品时,在末尾加 [ACTION:invite_order:item=<item_id>,sku=<sku名>]\n" +
"- 禁止 markdown,emoji ≤1 个/句\n\n" +
"【本轮买家附图描述(由视觉模型生成)】\n" +
"{{$" + QWEN + ".answerText$}}\n\n" +
"【输入约定】\n" +
"- 上面那段如果是 NO_IMAGE,表示买家没发图,直接按用户问题回答即可,不要提\"图片\"二字\n" +
"- 如果是实际描述,把它当成已知事实,综合用户问题一起回答\n\n" +
"【输出格式】\n" +
"直接给买家回复,不要解释你在做什么。"
);

function fixNodes(nodes) {
  for (var i = 0; i < nodes.length; i++) {
    var n = nodes[i];
    if (n.nodeId !== DEEPSEEK) continue;
    for (var j = 0; j < n.inputs.length; j++) {
      var inp = n.inputs[j];
      if (inp.key === "userChatInput") {
        inp.value = [START, "userChatInput"];   // <-- 强制数组引用
      } else if (inp.key === "systemPrompt") {
        inp.value = NEW_SYS_PROMPT;
      }
    }
  }
  return nodes;
}

// 新 edges:线性
var NEW_EDGES = [
  { source: START,    target: QWEN,
    sourceHandle: START + "-source-right",   targetHandle: QWEN + "-target-left" },
  { source: QWEN,     target: DATASET,
    sourceHandle: QWEN + "-source-right",    targetHandle: DATASET + "-target-left" },
  { source: DATASET,  target: DEEPSEEK,
    sourceHandle: DATASET + "-source-right", targetHandle: DEEPSEEK + "-target-left" },
];

// === 1) apps.modules ===
var app = db.apps.findOne({_id: V2_ID});
app.modules = fixNodes(app.modules);
db.apps.updateOne({_id: V2_ID}, {$set: {modules: app.modules, edges: NEW_EDGES, updateTime: new Date()}});
print("APP_UPDATED");

// === 2) app_versions.nodes/edges ===
db.app_versions.find({appId: V2_ID}).forEach(function(v) {
  v.nodes = fixNodes(v.nodes);
  db.app_versions.updateOne({_id: v._id}, {$set: {nodes: v.nodes, edges: NEW_EDGES}});
});
print("VERSIONS_UPDATED");

// === 3) 立即回读验证 ===
var ver2 = db.app_versions.findOne({appId: V2_ID});
var ds2 = ver2.nodes.find(function(n){ return n.nodeId === DEEPSEEK; });
var uci = ds2.inputs.find(function(i){ return i.key === "userChatInput"; });
print("POST_FIX userChatInput type: " + (Array.isArray(uci.value) ? "ARRAY[" + uci.value.length + "]" : (typeof uci.value)));
print("POST_FIX userChatInput value: " + JSON.stringify(uci.value).substr(0,80));
print("POST_FIX edges count: " + ver2.edges.length);
ver2.edges.forEach(function(e){ print("  EDGE: " + e.source + " -> " + e.target); });
