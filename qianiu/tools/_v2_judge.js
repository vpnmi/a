// v2 工作流改造:加判断器分流
// IF (文件链接 isEmpty)  → 知识库搜索        // 仅文,跳过 Qwen
// ELSE (文件链接 非空)   → Qwen + 知识库搜索  // 有图,两路并跑

var V2 = ObjectId("69f5d618f05a95727ff294ab");
var JUDGE = "q5TqknefGNi15Otw";
var QWEN  = "9652fcfd7a2c";
var KB    = "iKBoX2vIzETU";
var DEEP  = "7BdojPlukIQw";
var START = "workflowStartNodeId";

// 1) 判断器 inputs.ifElseList:1 个条件,文件链接 isEmpty
var IFELSELIST = [
  {
    condition: "AND",
    list: [
      {
        variable: [START, "userFiles"],
        condition: "isEmpty",
        value: "",
        valueType: "input"
      }
    ]
  }
];

// 2) 全新 edges
var NEW_EDGES = [
  // 流程开始 → 判断器
  { source: START, target: JUDGE,
    sourceHandle: START + "-source-right",
    targetHandle: JUDGE + "-target-left" },
  // 判断器 IF (仅文) → 知识库搜索
  { source: JUDGE, target: KB,
    sourceHandle: JUDGE + "-source-IF",
    targetHandle: KB + "-target-left" },
  // 判断器 ELSE (有图) → Qwen
  { source: JUDGE, target: QWEN,
    sourceHandle: JUDGE + "-source-ELSE",
    targetHandle: QWEN + "-target-left" },
  // 判断器 ELSE → 知识库搜索(混合时 KB 也跑)
  { source: JUDGE, target: KB,
    sourceHandle: JUDGE + "-source-ELSE",
    targetHandle: KB + "-target-left" },
  // Qwen → DeepSeek
  { source: QWEN, target: DEEP,
    sourceHandle: QWEN + "-source-right",
    targetHandle: DEEP + "-target-left" },
  // 知识库搜索 → DeepSeek
  { source: KB, target: DEEP,
    sourceHandle: KB + "-source-right",
    targetHandle: DEEP + "-target-left" }
];

// 3) 把判断器 inputs.ifElseList 写好
function patchJudge(nodes) {
  for (var i = 0; i < nodes.length; i++) {
    if (nodes[i].nodeId !== JUDGE) continue;
    for (var j = 0; j < nodes[i].inputs.length; j++) {
      if (nodes[i].inputs[j].key === "ifElseList") {
        nodes[i].inputs[j].value = IFELSELIST;
      }
    }
  }
  return nodes;
}

// === apps.modules + edges ===
var app = db.apps.findOne({_id: V2});
app.modules = patchJudge(app.modules);
db.apps.updateOne({_id: V2}, {$set: {modules: app.modules, edges: NEW_EDGES, updateTime: new Date()}});
print("APP_UPDATED");

// === app_versions.nodes + edges ===
db.app_versions.find({appId: V2}).forEach(function(v) {
  v.nodes = patchJudge(v.nodes);
  db.app_versions.updateOne({_id: v._id}, {$set: {nodes: v.nodes, edges: NEW_EDGES}});
});
print("VERSIONS_UPDATED");

// === 验证 ===
var ver = db.app_versions.findOne({appId: V2});
print("EDGES_COUNT=" + ver.edges.length);
ver.edges.forEach(function(e){
  print("  " + e.source + "[" + e.sourceHandle + "] -> " + e.target);
});
var judge = ver.nodes.find(function(n){ return n.nodeId === JUDGE; });
var ifList = judge.inputs.find(function(i){ return i.key === "ifElseList"; });
print("JUDGE_CONDITIONS=" + JSON.stringify(ifList.value));
