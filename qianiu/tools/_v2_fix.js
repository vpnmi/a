// 修 v2 DeepSeek 节点的引用问题
// 1) userChatInput 改回纯引用 [start, userChatInput]
// 2) 模板拼接搬到 systemPrompt(用 {{$qwen.answerText$}} 注入图描述)

var V2_ID = ObjectId("69f5d618f05a95727ff294ab");
var DEEPSEEK_NODE = "7BdojPlukIQw";
var QWEN_NODE = "9652fcfd7a2c";
var START_NODE = "workflowStartNodeId";

var NEW_SYS_PROMPT = (
"你是「ai产品服务旗舰店」的资深淘宝客服。\n\n" +
"【规则】\n" +
"- 语气热情专业,回复简洁(≤80字)\n" +
"- 不知道的事直接说\"亲我帮您核实下\",不要编造\n" +
"- 推荐商品时,在末尾加 [ACTION:invite_order:item=<item_id>,sku=<sku名>]\n" +
"- 禁止 markdown,emoji ≤1 个/句\n\n" +
"【本轮买家附图描述(由视觉模型生成)】\n" +
"{{$" + QWEN_NODE + ".answerText$}}\n\n" +
"【输入约定】\n" +
"- 上面那段如果是 NO_IMAGE,表示买家没发图,直接按用户问题回答即可,**不要提\"图片\"二字**\n" +
"- 如果是实际描述,把它当成已知事实,综合用户问题一起回答\n\n" +
"【输出格式】\n" +
"直接给买家回复,不要解释你在做什么。"
);

function fixNode(nodes) {
  return nodes.map(function(n) {
    if (n.nodeId !== DEEPSEEK_NODE) return n;
    n.inputs = n.inputs.map(function(inp) {
      if (inp.key === "userChatInput") {
        // 纯引用,跟 simple App 同款
        inp.value = [START_NODE, "userChatInput"];
      } else if (inp.key === "systemPrompt") {
        inp.value = NEW_SYS_PROMPT;
      }
      return inp;
    });
    return n;
  });
}

// 修 apps.modules
var app = db.apps.findOne({_id: V2_ID});
app.modules = fixNode(app.modules);
db.apps.updateOne({_id: V2_ID}, {$set: {modules: app.modules, updateTime: new Date()}});
print("APP_UPDATED");

// 修 app_versions.nodes(编辑器从这读)
db.app_versions.find({appId: V2_ID}).forEach(function(v) {
  v.nodes = fixNode(v.nodes);
  db.app_versions.updateOne({_id: v._id}, {$set: {nodes: v.nodes}});
});
print("VERSIONS_UPDATED");
