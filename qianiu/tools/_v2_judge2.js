// v2 工作流改造 v2:加判断器分流 + 新建独立 publish 版本(避开 autosave)
// 设计:
//   IF (文件链接 isEmpty)  → 知识库搜索      // 仅文,跳过 Qwen
//   ELSE (文件链接 非空)   → Qwen + 知识库搜索  // 有图,两路并跑

var V2 = ObjectId("69f5d618f05a95727ff294ab");
var JUDGE = "q5TqknefGNi15Otw";
var QWEN  = "9652fcfd7a2c";
var KB    = "iKBoX2vIzETU";
var DEEP  = "7BdojPlukIQw";
var START = "workflowStartNodeId";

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

var NEW_EDGES = [
  { source: START, target: JUDGE,
    sourceHandle: START + "-source-right",
    targetHandle: JUDGE + "-target-left" },
  { source: JUDGE, target: KB,
    sourceHandle: JUDGE + "-source-IF",
    targetHandle: KB + "-target-left" },
  { source: JUDGE, target: QWEN,
    sourceHandle: JUDGE + "-source-ELSE",
    targetHandle: QWEN + "-target-left" },
  { source: JUDGE, target: KB,
    sourceHandle: JUDGE + "-source-ELSE",
    targetHandle: KB + "-target-left" },
  { source: QWEN, target: DEEP,
    sourceHandle: QWEN + "-source-right",
    targetHandle: DEEP + "-target-left" },
  { source: KB, target: DEEP,
    sourceHandle: KB + "-source-right",
    targetHandle: DEEP + "-target-left" }
];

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

// === 1) 更新 apps.modules + edges ===
var app = db.apps.findOne({_id: V2});
app.modules = patchJudge(app.modules);
db.apps.updateOne({_id: V2}, {$set: {modules: app.modules, edges: NEW_EDGES, updateTime: new Date()}});
print("APP_UPDATED");

// === 2) 干掉所有 autosave 历史(防 UI 加载到旧版) ===
var delRes = db.app_versions.deleteMany({appId: V2});
print("OLD_VERSIONS_DELETED=" + delRes.deletedCount);

// === 3) 插入一条全新 publish 版本作为唯一最新 ===
var newVer = {
  appId: V2,
  tmbId: app.tmbId,
  isAutoSave: false,
  isPublish: true,
  versionName: "judge-2branch-v1",
  time: new Date(),
  chatConfig: app.chatConfig,
  nodes: app.modules,
  edges: NEW_EDGES
};
var r = db.app_versions.insertOne(newVer);
print("NEW_VERSION_ID=" + r.insertedId);

// === 4) 验证 ===
var ver = db.app_versions.findOne({appId: V2});
print("VERIFY_EDGES=" + ver.edges.length);
ver.edges.forEach(function(e){
  print("  " + e.source + "[" + e.sourceHandle.substr(-15) + "] -> " + e.target);
});
var judge = ver.nodes.find(function(n){ return n.nodeId === JUDGE; });
var ifList = judge.inputs.find(function(i){ return i.key === "ifElseList"; });
print("VERIFY_BRANCHES=" + ifList.value.length);
print("VERIFY_COND=" + JSON.stringify(ifList.value));
