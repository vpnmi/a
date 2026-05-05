<template>
  <WbPageHeader title="客户沟通" subtitle="买家问答、商品评价与聊天 — 一处管理三类消息">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="refreshAll">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
    </template>
  </WbPageHeader>

  <div v-if="!shop.currentSid" class="wb-alert" style="margin-bottom: 14px;">
    <i class="fa fa-info-circle"></i>
    <span>请先在顶栏选择店铺。Questions/Feedbacks/Chats 需 Token 含"Questions and feedbacks"权限。</span>
  </div>

  <!-- KPI -->
  <div class="wb-stat-grid" v-if="shop.currentSid">
    <WbStatCard label="待回复评价" :value="counts.feedbacks" icon="commenting-o" tone="warning" :hint="counts.feedbacksRating != null ? ('平均评分 ' + counts.feedbacksRating.toFixed(1) + ' ★') : ''" />
    <WbStatCard label="今日待回复问答" :value="counts.questionsToday" icon="question-circle" tone="info" :hint="counts.questionsAll != null ? ('累计 ' + counts.questionsAll) : ''" />
    <WbStatCard label="未读消息(总)" :value="counts.newMessages" icon="envelope" tone="danger" hint="含评价/问答/聊天" />
    <WbStatCard label="聊天会话" :value="chats.length" icon="comments" tone="success" />
  </div>

  <div class="wb-tabs">
    <button class="wb-tab" :class="{ 'is-active': tab === 'feedbacks' }" @click="switchTab('feedbacks')">
      <i class="fa fa-commenting-o" style="margin-right: 4px;"></i> 评价
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'questions' }" @click="switchTab('questions')">
      <i class="fa fa-question-circle" style="margin-right: 4px;"></i> 问答
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'chats' }" @click="switchTab('chats')">
      <i class="fa fa-comments" style="margin-right: 4px;"></i> 聊天
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'templates' }" @click="switchTab('templates')">
      <i class="fa fa-file-text-o" style="margin-right: 4px;"></i> 回复模板
    </button>
  </div>

  <!-- ========== Feedbacks ========== -->
  <div v-if="tab === 'feedbacks'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">状态</label>
          <select v-model="fb.filter.isAnswered" class="wb-input" style="width: 130px;" @change="loadFeedbacks">
            <option value="false">待回复</option>
            <option value="true">已回复</option>
          </select>
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">nm</label>
          <input v-model="fb.filter.nmId" class="wb-input" style="width: 140px;" placeholder="指定 nm ID" @keyup.enter="loadFeedbacks" />
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">日期</label>
          <input type="date" v-model="fb.filter.dateFrom" class="wb-input" />
          <span class="small text-muted">~</span>
          <input type="date" v-model="fb.filter.dateTo" class="wb-input" />
        </div>
        <label class="small" style="display: inline-flex; align-items: center; gap: 4px;">
          <input type="checkbox" v-model="fb.filter.archive" @change="loadFeedbacks" />
          归档(>30 天)
        </label>
        <div class="wb-toolbar-grow"></div>
        <div class="wb-toolbar-group">
          <button class="wb-btn wb-btn--primary wb-btn--sm" @click="loadFeedbacks">查询</button>
          <button class="wb-btn wb-btn--ghost wb-btn--sm" :disabled="!shop.currentSid" @click="downloadReport('feedbacks')">
            <i class="fa fa-download"></i> 导出 XLSX
          </button>
        </div>
      </div>
    </WbCard>

    <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-top: 10px;">
      <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
      <span>{{ msg.text }}</span>
    </div>

    <WbCard body-class="wb-card-body--flush" style="margin-top: 10px;">
      <WbEmpty v-if="!loading && !fb.items.length" icon="commenting-o" title="暂无评价" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <div v-else>
        <div v-for="f in fb.items" :key="f.id" class="wb-fb-row">
          <div class="wb-fb-head">
            <div class="wb-fb-rating">
              <span v-for="i in 5" :key="i" :class="{ filled: i <= (f.productValuation || 0) }">★</span>
              <span class="num">{{ f.productValuation }}</span>
            </div>
            <div class="wb-fb-meta">
              <strong>{{ f.userName || "匿名" }}</strong> ·
              <span class="mono">nm {{ f.nmId }}</span> ·
              <span class="text-muted">{{ fmtTime(f.createdDate) }}</span>
              <span v-if="f.wasViewed === false" class="wb-badge wb-badge--danger" style="margin-left: 6px;">未读</span>
              <span v-if="f.isAbleSupplierFeedbackValuation" class="wb-badge wb-badge--info" style="margin-left: 4px;">可评价</span>
              <span v-if="f.isAbleSupplierProductValuation" class="wb-badge wb-badge--info" style="margin-left: 4px;">可评商品</span>
            </div>
          </div>
          <div class="wb-fb-product">
            <img v-if="(f.productDetails || {}).productUrl" :src="(f.productDetails || {}).productUrl" />
            <div class="text-clamp-2" style="font-size: 13px;">
              {{ (f.productDetails || {}).productName || "—" }}
            </div>
          </div>
          <div v-if="f.pros" class="wb-fb-body"><i class="fa fa-plus-circle" style="color: var(--wb2-success);"></i> {{ f.pros }}</div>
          <div v-if="f.cons" class="wb-fb-body"><i class="fa fa-minus-circle" style="color: var(--wb2-danger);"></i> {{ f.cons }}</div>
          <div v-if="f.text" class="wb-fb-body">{{ f.text }}</div>
          <div v-if="Array.isArray(f.photoLinks) && f.photoLinks.length" class="wb-fb-photos">
            <a v-for="(p, i) in f.photoLinks" :key="i" :href="(p && (p.fullSize || p.miniSize)) || p" target="_blank" rel="noreferrer">
              <img :src="(p && (p.miniSize || p.fullSize)) || p" />
            </a>
          </div>
          <div v-if="f.answer && f.answer.text" class="wb-fb-answer">
            <i class="fa fa-reply"></i>
            <div>
              <strong>卖家回复</strong>
              <span class="small text-muted" style="margin-left: 6px;">{{ fmtTime(f.answer.createDate) }}</span>
              <span v-if="f.answer.state" class="wb-badge" style="margin-left: 4px;">{{ f.answer.state }}</span>
              <div style="margin-top: 4px;">{{ f.answer.text }}</div>
            </div>
          </div>
          <div class="wb-fb-actions">
            <button v-if="!f.answer" class="wb-btn wb-btn--primary wb-btn--sm" @click="openAnswer(f, 'new')">
              <i class="fa fa-reply"></i> 回复
            </button>
            <button v-else class="wb-btn wb-btn--default wb-btn--sm" @click="openAnswer(f, 'edit')">
              <i class="fa fa-pencil"></i> 编辑回复
            </button>
            <button class="wb-btn wb-btn--danger wb-btn--sm" @click="openComplaint(f)">
              <i class="fa fa-flag"></i> 投诉评价
            </button>
          </div>
        </div>
      </div>
    </WbCard>

    <div v-if="fb.items.length" style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
      <span class="small text-muted">本页 {{ fb.items.length }} 条</span>
      <div style="display: flex; gap: 6px;">
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="fb.skip <= 0 || loading" @click="fb.skip = Math.max(0, fb.skip - 30); loadFeedbacks()">上一页</button>
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || fb.items.length < 30" @click="fb.skip += 30; loadFeedbacks()">下一页</button>
      </div>
    </div>
  </div>

  <!-- ========== Questions ========== -->
  <div v-else-if="tab === 'questions'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">状态</label>
          <select v-model="q.filter.isAnswered" class="wb-input" style="width: 130px;" @change="loadQuestions">
            <option value="false">待回复</option>
            <option value="true">已回复</option>
          </select>
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">nm</label>
          <input v-model="q.filter.nmId" class="wb-input" style="width: 140px;" placeholder="指定 nm ID" @keyup.enter="loadQuestions" />
        </div>
        <div class="wb-toolbar-grow"></div>
        <div class="wb-toolbar-group">
          <button class="wb-btn wb-btn--primary wb-btn--sm" @click="loadQuestions">查询</button>
          <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="downloadReport('questions')">
            <i class="fa fa-download"></i> 导出 XLSX
          </button>
        </div>
      </div>
    </WbCard>

    <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-top: 10px;">
      <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
      <span>{{ msg.text }}</span>
    </div>

    <WbCard body-class="wb-card-body--flush" style="margin-top: 10px;">
      <WbEmpty v-if="!loading && !q.items.length" icon="question-circle" title="暂无问题" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <div v-else>
        <div v-for="it in q.items" :key="it.id" class="wb-fb-row">
          <div class="wb-fb-head">
            <div class="wb-fb-meta">
              <strong>{{ it.userName || "匿名" }}</strong> ·
              <span class="mono">nm {{ it.productDetails ? it.productDetails.nmId : "—" }}</span> ·
              <span class="text-muted">{{ fmtTime(it.createdDate) }}</span>
              <span v-if="it.wasViewed === false" class="wb-badge wb-badge--danger" style="margin-left: 6px;">未读</span>
            </div>
          </div>
          <div class="wb-fb-body">{{ it.text }}</div>
          <div v-if="it.answer && it.answer.text" class="wb-fb-answer">
            <i class="fa fa-reply"></i>
            <div>
              <strong>卖家回复</strong>
              <span class="small text-muted" style="margin-left: 6px;">{{ fmtTime(it.answer.createDate) }}</span>
              <div style="margin-top: 4px;">{{ it.answer.text }}</div>
            </div>
          </div>
          <div class="wb-fb-actions">
            <button v-if="it.wasViewed === false" class="wb-btn wb-btn--ghost wb-btn--sm" @click="markQuestionViewed(it)">
              <i class="fa fa-check"></i> 标记已读
            </button>
            <button v-if="!it.answer" class="wb-btn wb-btn--primary wb-btn--sm" @click="openQuestionReply(it, 'answer')">
              <i class="fa fa-reply"></i> 回复
            </button>
            <button v-else class="wb-btn wb-btn--default wb-btn--sm" @click="openQuestionReply(it, 'edit')">
              <i class="fa fa-pencil"></i> 编辑回复
            </button>
            <button v-if="!it.answer" class="wb-btn wb-btn--danger wb-btn--sm" @click="rejectQuestion(it)">
              <i class="fa fa-times"></i> 拒绝
            </button>
          </div>
        </div>
      </div>
    </WbCard>

    <div v-if="q.items.length" style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
      <span class="small text-muted">本页 {{ q.items.length }} 条</span>
      <div style="display: flex; gap: 6px;">
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="q.skip <= 0 || loading" @click="q.skip = Math.max(0, q.skip - 30); loadQuestions()">上一页</button>
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || q.items.length < 30" @click="q.skip += 30; loadQuestions()">下一页</button>
      </div>
    </div>
  </div>

  <!-- ========== Chats ========== -->
  <div v-else-if="tab === 'chats'">
    <WbCard body-class="wb-card-body--flush">
      <WbEmpty v-if="!loading && !chats.length" icon="comments-o" title="暂无聊天会话" desc="买家通过 WB 站内信发起对话后会出现在这里" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th>会话 ID</th>
            <th>买家</th>
            <th>最新消息</th>
            <th>时间</th>
            <th style="width: 130px; text-align: right;">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in chats" :key="c.chatID || c.id">
            <td class="mono small">{{ c.chatID || c.id }}</td>
            <td>{{ c.clientName || "匿名" }}</td>
            <td class="small text-clamp-2">{{ c.lastMsg || c.latestText || "—" }}</td>
            <td class="small text-muted">{{ fmtTime(c.updatedAt || c.lastMessageTime) }}</td>
            <td style="text-align: right;">
              <button class="wb-btn wb-btn--primary wb-btn--sm" @click="openChat(c)">
                <i class="fa fa-reply"></i> 回复
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </WbCard>
    <p class="small text-muted" style="margin-top: 10px; text-align: center;">
      <i class="fa fa-info-circle"></i>
      聊天列表限 10 req/10s;发送消息需要 <code class="mono">replySign</code>(由 <code class="mono">/seller/events</code> 返回)。
    </p>
  </div>

  <!-- ========== Templates ========== -->
  <div v-else-if="tab === 'templates'">
    <div style="margin-bottom: 12px; display: flex; gap: 8px; align-items: center;">
      <select v-model.number="tpl.templateType" class="wb-input" style="width: 160px;" @change="loadTemplates">
        <option :value="1">问答模板</option>
        <option :value="2">评价模板</option>
      </select>
      <div style="flex: 1 1 auto;"></div>
      <button class="wb-btn wb-btn--primary wb-btn--sm" @click="openNewTemplate">
        <i class="fa fa-plus"></i> 新建模板
      </button>
    </div>
    <WbCard body-class="wb-card-body--flush">
      <WbEmpty v-if="!loading && !tpl.items.length" icon="file-text-o" title="暂无模板" desc="各类最多 10 条,共上限 20" />
      <table v-else-if="tpl.items.length" class="wb-table">
        <thead>
          <tr>
            <th style="width: 60px;">ID</th>
            <th style="width: 200px;">名称</th>
            <th>内容</th>
            <th style="width: 120px; text-align: right;">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="t in tpl.items" :key="t.id">
            <td class="mono small">{{ t.id }}</td>
            <td><strong>{{ t.name }}</strong></td>
            <td class="small text-clamp-2">{{ t.text }}</td>
            <td style="text-align: right;">
              <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="openEditTemplate(t)"><i class="fa fa-pencil"></i></button>
              <button class="wb-btn wb-btn--danger wb-btn--sm" @click="deleteTemplate(t)"><i class="fa fa-trash"></i></button>
            </td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>

  <!-- ========== 回复对话框 ========== -->
  <div v-if="answerDlg.open" class="wb-modal-overlay" @click.self="answerDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>{{ answerDlg.mode === "edit" ? "编辑回复" : "回复" }} · {{ answerDlg.kind === "question" ? "问答" : "评价" }}</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="answerDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p v-if="answerDlg.preview" class="wb-modal-quote">{{ answerDlg.preview }}</p>
        <div v-if="tpl.quick.length" style="margin-bottom: 10px; display: flex; flex-wrap: wrap; gap: 4px;">
          <span class="small text-muted">快捷模板:</span>
          <button v-for="t in tpl.quick" :key="t.id" class="wb-btn wb-btn--ghost wb-btn--sm"
            @click="answerDlg.text = (answerDlg.text || '') + t.text">
            {{ t.name }}
          </button>
        </div>
        <textarea v-model="answerDlg.text" class="wb-input" rows="5" :placeholder="answerDlg.mode === 'edit' ? '修改回复内容(60 天内仅能改 1 次)' : '请输入回复内容'"></textarea>
        <div class="small text-muted" style="margin-top: 4px;">{{ (answerDlg.text || "").length }} 字</div>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="answerDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching || !(answerDlg.text || '').trim()" @click="submitAnswer">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-check'"></i>
          提交
        </button>
      </footer>
    </div>
  </div>

  <!-- ========== 投诉/拒绝对话框 ========== -->
  <div v-if="complaintDlg.open" class="wb-modal-overlay" @click.self="complaintDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>投诉评价</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="complaintDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p class="small text-muted">投诉评价需选择合适的原因,WB 审核通过后评价会被下线。</p>
        <label class="wb-label" style="margin-top: 10px;">投诉原因代码</label>
        <input v-model="complaintDlg.reason" class="wb-input" placeholder="整数,见 /supplier-valuations 字典" />
        <p class="small text-muted" style="margin-top: 6px;">
          常见:1=违反规则 2=语言不当 3=非本商品评价 4=广告/外链 — 请以当前 Token 实际返回的字典为准。
        </p>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="complaintDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--danger" :disabled="batching || !complaintDlg.reason" @click="submitComplaint">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-flag'"></i>
          提交投诉
        </button>
      </footer>
    </div>
  </div>

  <!-- ========== 聊天对话框 ========== -->
  <div v-if="chatDlg.open" class="wb-modal-overlay" @click.self="chatDlg.open = false">
    <div class="wb-modal" style="width: min(560px, 100%);">
      <header class="wb-modal-head">
        <h3>发送消息 · {{ chatDlg.clientName }}</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="chatDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p class="small text-muted">
          文本 ≤ 1000 字符。replySign 已从会话列表获取:
          <code class="mono">{{ chatDlg.replySign.slice(0, 12) }}…</code>
        </p>
        <textarea v-model="chatDlg.message" class="wb-input" rows="5" maxlength="1000" placeholder="回复内容"></textarea>
        <div class="small text-muted" style="margin-top: 4px;">{{ (chatDlg.message || "").length }} / 1000 字</div>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="chatDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching || !(chatDlg.message || '').trim() || !chatDlg.replySign" @click="sendChatMessage">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-paper-plane'"></i>
          发送
        </button>
      </footer>
    </div>
  </div>

  <!-- ========== 模板编辑对话框 ========== -->
  <div v-if="tplDlg.open" class="wb-modal-overlay" @click.self="tplDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>{{ tplDlg.edit ? "编辑模板" : "新建模板" }}</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="tplDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <label class="wb-label">名称</label>
        <input v-model="tplDlg.name" class="wb-input" maxlength="50" />
        <label class="wb-label" style="margin-top: 10px;">内容</label>
        <textarea v-model="tplDlg.text" class="wb-input" rows="5" maxlength="1000"></textarea>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="tplDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching || !tplDlg.name.trim() || !tplDlg.text.trim()" @click="submitTemplate">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-check'"></i> 保存
        </button>
      </footer>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbStatCard from "../../components/WbStatCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const shop = useShopStore();

const tab = ref("feedbacks");
const loading = ref(false);
const batching = ref(false);
const msg = ref(null);

const counts = reactive({
  feedbacks: "—",
  feedbacksRating: null,
  questionsToday: "—",
  questionsAll: null,
  newMessages: "—",
});

// Feedbacks
const fb = reactive({
  items: [],
  skip: 0,
  filter: { isAnswered: "false", nmId: "", dateFrom: "", dateTo: "", archive: false },
});

// Questions
const q = reactive({
  items: [],
  skip: 0,
  filter: { isAnswered: "false", nmId: "" },
});

// Chats
const chats = ref([]);

// Templates
const tpl = reactive({
  items: [],
  quick: [], // 当前 Tab 可用的快捷模板
  templateType: 2,
});

// 对话框
const answerDlg = reactive({
  open: false,
  kind: "feedback", // "feedback" / "question"
  mode: "new", // "new" / "edit"
  id: "",
  text: "",
  preview: "",
});
const complaintDlg = reactive({ open: false, id: "", reason: "" });
const chatDlg = reactive({ open: false, replySign: "", message: "", clientName: "" });
const tplDlg = reactive({ open: false, edit: false, id: 0, name: "", text: "", templateType: 2 });

function fmtTime(t) {
  if (!t) return "—";
  try {
    const d = new Date(t);
    if (isNaN(d.getTime())) return String(t);
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch (e) {
    return String(t);
  }
}

async function refreshCounts() {
  if (!shop.currentSid) return;
  try {
    const fu = await http.get("/api/wb/comm/feedbacks/count-unanswered", { query: { seller_sid: shop.currentSid } });
    if (fu.ok) {
      counts.feedbacks = fu.data.countUnanswered ?? fu.data.countUnansweredToday ?? "—";
      if (fu.data.valuation != null) counts.feedbacksRating = Number(fu.data.valuation);
    }
    const qu = await http.get("/api/wb/comm/questions/count-unanswered", { query: { seller_sid: shop.currentSid } });
    if (qu.ok) {
      counts.questionsToday = qu.data.countUnansweredToday ?? "—";
      counts.questionsAll = qu.data.countUnanswered ?? null;
    }
    const nu = await http.get("/api/wb/comm/new-counts", { query: { seller_sid: shop.currentSid } });
    if (nu.ok) {
      const d = nu.data || {};
      counts.newMessages = (d.hasNewQuestions ? 1 : 0) + (d.hasNewFeedbacks ? 1 : 0);
    }
  } catch (e) {}
}

async function refreshAll() {
  await refreshCounts();
  if (tab.value === "feedbacks") await loadFeedbacks();
  else if (tab.value === "questions") await loadQuestions();
  else if (tab.value === "chats") await loadChats();
  else if (tab.value === "templates") await loadTemplates();
}

function switchTab(v) {
  tab.value = v;
  msg.value = null;
  if (v === "feedbacks" && !fb.items.length) loadFeedbacks();
  else if (v === "questions" && !q.items.length) loadQuestions();
  else if (v === "chats") loadChats();
  else if (v === "templates") loadTemplates();
}

// ---- Feedbacks ----
async function loadFeedbacks() {
  if (!shop.currentSid) return;
  loading.value = true;
  msg.value = null;
  try {
    const query = {
      seller_sid: shop.currentSid,
      isAnswered: fb.filter.isAnswered,
      nmId: fb.filter.nmId || undefined,
      dateFrom: fb.filter.dateFrom ? Math.floor(new Date(fb.filter.dateFrom).getTime() / 1000) : undefined,
      dateTo: fb.filter.dateTo ? Math.floor(new Date(fb.filter.dateTo).getTime() / 1000) : undefined,
      take: 30,
      skip: fb.skip,
      archive: fb.filter.archive ? "1" : "0",
    };
    const data = await http.get("/api/wb/comm/feedbacks/list", { query });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data.data || data.data || {};
    fb.items = Array.isArray(inner.feedbacks) ? inner.feedbacks : (Array.isArray(inner) ? inner : []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    fb.items = [];
  } finally {
    loading.value = false;
  }
}

function openAnswer(f, mode) {
  answerDlg.kind = "feedback";
  answerDlg.mode = mode;
  answerDlg.id = f.id;
  answerDlg.text = mode === "edit" ? (f.answer && f.answer.text) || "" : "";
  answerDlg.preview = f.text || "";
  answerDlg.open = true;
  tpl.templateType = 2;
  loadQuickTemplates();
}

function openComplaint(f) {
  complaintDlg.id = f.id;
  complaintDlg.reason = "";
  complaintDlg.open = true;
}

async function submitComplaint() {
  batching.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/wb/comm/feedbacks/complaint", {
      seller_sid: shop.currentSid,
      id: complaintDlg.id,
      supplierComplaintReason: parseInt(complaintDlg.reason, 10),
    });
    if (!data.ok) throw new Error(data.error || "投诉失败");
    msg.value = { err: false, text: "投诉已提交,WB 审核中" };
    complaintDlg.open = false;
    await loadFeedbacks();
  } catch (e) {
    msg.value = { err: true, text: e.message || "投诉失败" };
  } finally {
    batching.value = false;
  }
}

// ---- Questions ----
async function loadQuestions() {
  if (!shop.currentSid) return;
  loading.value = true;
  msg.value = null;
  try {
    const data = await http.get("/api/wb/comm/questions/list", {
      query: {
        seller_sid: shop.currentSid,
        isAnswered: q.filter.isAnswered,
        nmId: q.filter.nmId || undefined,
        take: 30,
        skip: q.skip,
      },
    });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data.data || data.data || {};
    q.items = Array.isArray(inner.questions) ? inner.questions : (Array.isArray(inner) ? inner : []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    q.items = [];
  } finally {
    loading.value = false;
  }
}

function openQuestionReply(it, mode) {
  answerDlg.kind = "question";
  answerDlg.mode = mode;
  answerDlg.id = it.id;
  answerDlg.text = mode === "edit" ? (it.answer && it.answer.text) || "" : "";
  answerDlg.preview = it.text || "";
  answerDlg.open = true;
  tpl.templateType = 1;
  loadQuickTemplates();
}

async function markQuestionViewed(it) {
  try {
    await http.post("/api/wb/comm/questions/patch", {
      seller_sid: shop.currentSid,
      id: it.id,
      wasViewed: true,
    });
    it.wasViewed = true;
  } catch (e) {}
}

async function rejectQuestion(it) {
  if (!confirm("拒绝这个问题?拒绝后买家可以看到回复失败状态。")) return;
  try {
    await http.post("/api/wb/comm/questions/patch", {
      seller_sid: shop.currentSid,
      id: it.id,
      state: "none",
    });
    msg.value = { err: false, text: "已拒绝" };
    await loadQuestions();
  } catch (e) {
    msg.value = { err: true, text: e.message || "拒绝失败" };
  }
}

// ---- 统一提交回复 ----
async function submitAnswer() {
  batching.value = true;
  msg.value = null;
  try {
    if (answerDlg.kind === "feedback") {
      const path = answerDlg.mode === "edit" ? "/api/wb/comm/feedbacks/answer-edit" : "/api/wb/comm/feedbacks/answer";
      const data = await http.post(path, {
        seller_sid: shop.currentSid,
        id: answerDlg.id,
        text: answerDlg.text.trim(),
      });
      if (!data.ok) throw new Error(data.error || "提交失败");
      msg.value = { err: false, text: "回复已发布" };
      await loadFeedbacks();
    } else {
      // question
      const body = {
        seller_sid: shop.currentSid,
        id: answerDlg.id,
        answer: { text: answerDlg.text.trim() },
        state: "wbRu",
      };
      const data = await http.post("/api/wb/comm/questions/patch", body);
      if (!data.ok) throw new Error(data.error || "提交失败");
      msg.value = { err: false, text: "回复已发布" };
      await loadQuestions();
    }
    answerDlg.open = false;
  } catch (e) {
    msg.value = { err: true, text: e.message || "提交失败" };
  } finally {
    batching.value = false;
  }
}

// ---- Chats ----
async function loadChats() {
  if (!shop.currentSid) return;
  loading.value = true;
  msg.value = null;
  try {
    const [listRes, eventsRes] = await Promise.all([
      http.get("/api/wb/comm/chats/list", { query: { seller_sid: shop.currentSid } }),
      http.get("/api/wb/comm/chats/events", { query: { seller_sid: shop.currentSid } }),
    ]);
    const list = (listRes.data && (listRes.data.chats || listRes.data.data || listRes.data)) || [];
    const evts = (eventsRes.data && (eventsRes.data.events || eventsRes.data.data || eventsRes.data)) || [];
    // 按 chatID 合并最新 replySign 与最新消息
    const byChat = {};
    (Array.isArray(list) ? list : []).forEach((c) => {
      const id = c.chatID || c.chatId || c.id;
      if (id) byChat[id] = { ...c, chatID: id };
    });
    (Array.isArray(evts) ? evts : []).forEach((e) => {
      const id = e.chatID || e.chatId;
      if (!id) return;
      if (!byChat[id]) byChat[id] = { chatID: id };
      if (e.replySign) byChat[id].replySign = e.replySign;
      if (e.message || e.text) byChat[id].lastMsg = e.message || e.text;
      if (e.dateTime || e.createdAt) byChat[id].updatedAt = e.dateTime || e.createdAt;
      if (e.clientName || e.customerName) byChat[id].clientName = e.clientName || e.customerName;
    });
    chats.value = Object.values(byChat);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    chats.value = [];
  } finally {
    loading.value = false;
  }
}

function openChat(c) {
  chatDlg.replySign = c.replySign || "";
  chatDlg.clientName = c.clientName || "匿名";
  chatDlg.message = "";
  chatDlg.open = true;
  if (!chatDlg.replySign) {
    msg.value = { err: true, text: "此会话缺少 replySign,无法发送新消息。请等增量事件里出现后再试。" };
  }
}

async function sendChatMessage() {
  batching.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/wb/comm/chats/message", {
      seller_sid: shop.currentSid,
      replySign: chatDlg.replySign,
      message: chatDlg.message.trim(),
    });
    if (!data.ok) throw new Error(data.error || "发送失败");
    msg.value = { err: false, text: "消息已发送" };
    chatDlg.open = false;
    await loadChats();
  } catch (e) {
    msg.value = { err: true, text: e.message || "发送失败" };
  } finally {
    batching.value = false;
  }
}

// ---- Templates ----
async function loadTemplates() {
  if (!shop.currentSid) return;
  loading.value = true;
  try {
    const data = await http.get("/api/wb/comm/templates", {
      query: { seller_sid: shop.currentSid, templateType: tpl.templateType },
    });
    if (data.ok) {
      const inner = data.data.data || data.data || {};
      tpl.items = Array.isArray(inner.templates) ? inner.templates : (Array.isArray(inner) ? inner : []);
    } else {
      tpl.items = [];
    }
  } catch (e) {
    tpl.items = [];
  } finally {
    loading.value = false;
  }
}

async function loadQuickTemplates() {
  if (!shop.currentSid) return;
  try {
    const data = await http.get("/api/wb/comm/templates", {
      query: { seller_sid: shop.currentSid, templateType: tpl.templateType },
    });
    if (data.ok) {
      const inner = data.data.data || data.data || {};
      tpl.quick = (Array.isArray(inner.templates) ? inner.templates : (Array.isArray(inner) ? inner : [])).slice(0, 6);
    }
  } catch (e) {
    tpl.quick = [];
  }
}

function openNewTemplate() {
  tplDlg.edit = false;
  tplDlg.id = 0;
  tplDlg.name = "";
  tplDlg.text = "";
  tplDlg.templateType = tpl.templateType;
  tplDlg.open = true;
}
function openEditTemplate(t) {
  tplDlg.edit = true;
  tplDlg.id = t.id;
  tplDlg.name = t.name;
  tplDlg.text = t.text;
  tplDlg.templateType = tpl.templateType;
  tplDlg.open = true;
}
async function submitTemplate() {
  batching.value = true;
  try {
    if (tplDlg.edit) {
      const data = await http.post("/api/wb/comm/templates/update", {
        seller_sid: shop.currentSid,
        id: tplDlg.id,
        name: tplDlg.name,
        text: tplDlg.text,
      });
      if (!data.ok) throw new Error(data.error || "更新失败");
    } else {
      const data = await http.post("/api/wb/comm/templates/create", {
        seller_sid: shop.currentSid,
        templateType: tplDlg.templateType,
        name: tplDlg.name,
        text: tplDlg.text,
      });
      if (!data.ok) throw new Error(data.error || "创建失败");
    }
    tplDlg.open = false;
    await loadTemplates();
  } catch (e) {
    msg.value = { err: true, text: e.message };
  } finally {
    batching.value = false;
  }
}
async function deleteTemplate(t) {
  if (!confirm(`删除模板"${t.name}"?`)) return;
  try {
    await http.post("/api/wb/comm/templates/delete", {
      seller_sid: shop.currentSid,
      id: t.id,
    });
    await loadTemplates();
  } catch (e) {
    msg.value = { err: true, text: e.message || "删除失败" };
  }
}

// ---- 报表导出 ----
async function downloadReport(kind) {
  if (!shop.currentSid) return;
  const f = kind === "feedbacks" ? fb.filter : q.filter;
  const path = kind === "feedbacks" ? "/api/wb/comm/feedbacks/report" : "/api/wb/comm/questions/report";
  try {
    const data = await http.get(path, {
      query: {
        seller_sid: shop.currentSid,
        isAnswered: f.isAnswered,
        dateFrom: f.dateFrom ? Math.floor(new Date(f.dateFrom).getTime() / 1000) : undefined,
        dateTo: f.dateTo ? Math.floor(new Date(f.dateTo).getTime() / 1000) : undefined,
      },
    });
    if (!data.ok) throw new Error(data.error || "导出失败");
    const inner = data.data.data || data.data || {};
    const b64 = inner.file || inner.report || inner.xlsx;
    if (!b64) throw new Error("接口未返回文件内容");
    // base64 → blob
    const bin = atob(b64);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    const blob = new Blob([arr], {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${kind}-${new Date().toISOString().slice(0, 10)}.xlsx`;
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    msg.value = { err: true, text: e.message || "导出失败" };
  }
}

watch(() => shop.currentSid, () => refreshAll());
onMounted(() => {
  if (shop.currentSid) refreshAll();
});
</script>

<style scoped>
.wb-toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.wb-toolbar-group { display: flex; gap: 6px; align-items: center; }
.wb-toolbar-grow { flex: 1 1 auto; }

.wb-fb-row {
  padding: 14px 18px;
  border-bottom: 1px solid var(--wb2-divider);
}
.wb-fb-row:last-child { border-bottom: 0; }
.wb-fb-head {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 8px;
  flex-wrap: wrap;
}
.wb-fb-rating {
  display: inline-flex;
  gap: 1px;
  align-items: center;
  color: var(--wb2-text-4);
  font-size: 18px;
}
.wb-fb-rating .filled { color: #fbbf24; }
.wb-fb-rating .num {
  margin-left: 6px;
  font-size: 13px;
  color: var(--wb2-text-2);
  font-weight: 600;
}
.wb-fb-meta { font-size: 12px; color: var(--wb2-text-2); }
.wb-fb-product {
  display: flex;
  gap: 10px;
  align-items: center;
  background: var(--wb2-bg-subtle);
  padding: 8px 12px;
  border-radius: 8px;
  margin: 8px 0;
}
.wb-fb-product img { width: 40px; height: 40px; object-fit: cover; border-radius: 6px; }
.wb-fb-body {
  margin: 6px 0;
  font-size: 13.5px;
  line-height: 1.55;
  color: var(--wb2-text-1);
}
.wb-fb-photos {
  display: flex;
  gap: 6px;
  margin: 6px 0;
  flex-wrap: wrap;
}
.wb-fb-photos img {
  width: 60px;
  height: 60px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid var(--wb2-border);
}
.wb-fb-answer {
  margin-top: 8px;
  padding: 10px 12px;
  background: var(--wb2-brand-soft);
  border-radius: 8px;
  display: flex;
  gap: 8px;
  font-size: 13px;
  color: var(--wb2-brand-active);
}
.wb-fb-answer i.fa { margin-top: 3px; }
.wb-fb-actions {
  margin-top: 10px;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.wb-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.wb-table thead th {
  background: var(--wb2-bg-subtle);
  color: var(--wb2-text-3);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-border);
}
.wb-table tbody td {
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-divider);
}
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }

.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
.text-clamp-2 { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }

.wb-empty {
  padding: 48px 20px;
  text-align: center;
  color: var(--wb2-text-3);
}
.wb-empty i.fa { font-size: 38px; color: var(--wb2-text-4); margin-bottom: 10px; display: block; }
.wb-empty .title { font-size: 14px; }
.wb-empty .desc { font-size: 12px; color: var(--wb2-text-4); margin-top: 4px; }

.wb-modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(17, 24, 39, 0.4);
  z-index: 1050;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px;
}
.wb-modal {
  width: min(520px, 100%);
  background: #fff;
  border-radius: 14px;
  box-shadow: var(--wb2-shadow-lg);
  overflow: hidden;
}
.wb-modal-head {
  padding: 14px 18px;
  border-bottom: 1px solid var(--wb2-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.wb-modal-head h3 { margin: 0; font-size: 15px; font-weight: 600; }
.wb-modal-body { padding: 18px; }
.wb-modal-foot {
  padding: 12px 18px;
  border-top: 1px solid var(--wb2-border);
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}
.wb-modal-quote {
  border-left: 3px solid var(--wb2-border-strong);
  padding: 6px 10px;
  font-size: 13px;
  color: var(--wb2-text-3);
  background: var(--wb2-bg-subtle);
  border-radius: 0 6px 6px 0;
  margin: 0 0 14px;
  max-height: 120px;
  overflow-y: auto;
}
</style>
