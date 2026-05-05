<template>
  <WbPageHeader :title="title" :subtitle="subtitle">
    <template #actions>
      <router-link :to="{ name: 'collected-products' }" class="wb-btn wb-btn--ghost">
        <i class="fa fa-arrow-left"></i> 返回
      </router-link>
      <router-link
        :to="{ name: 'edit-product-legacy', query: { nm_id: nmId } }"
        class="wb-btn wb-btn--default"
        title="使用 legacy 完整编辑器(含变体矩阵/图片拖拽/deepseek 尺寸推断)"
      >
        <i class="fa fa-external-link"></i> Legacy 完整版
      </router-link>
      <button class="wb-btn wb-btn--primary" :disabled="saving" @click="onSave">
        <i class="fa" :class="saving ? 'fa-spinner fa-spin' : 'fa-save'"></i>
        {{ saving ? "保存中…" : "保存" }}
      </button>
    </template>
  </WbPageHeader>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-bottom: 14px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <div v-if="loading" class="wb-empty">
    <i class="fa fa-spinner fa-spin"></i>
    <div class="title">加载商品中…</div>
  </div>

  <div v-else-if="!item" class="wb-empty">
    <i class="fa fa-exclamation-triangle"></i>
    <div class="title">未找到商品</div>
    <div class="desc">请检查 nm_id 或从采集发布列表重新打开。</div>
  </div>

  <div v-else class="wb-ep-grid">
    <!-- 左列:基本字段 -->
    <div>
      <WbCard title="基本信息">
        <div class="wb-ep-field">
          <label class="wb-label">商品标题</label>
          <input v-model="form.title" class="wb-input" maxlength="500" placeholder="商品中文标题" />
          <div class="wb-ep-hint">{{ form.title.length }} / 500 字</div>
        </div>
        <div class="wb-ep-row">
          <div class="wb-ep-field">
            <label class="wb-label">品牌</label>
            <input v-model="form.brand" class="wb-input" maxlength="200" placeholder="品牌名" />
          </div>
          <div class="wb-ep-field">
            <label class="wb-label">商家货号</label>
            <input v-model="form.vendor_code" class="wb-input" maxlength="256" placeholder="自定义货号" />
          </div>
        </div>
        <div class="wb-ep-field">
          <label class="wb-label">商品描述</label>
          <textarea v-model="form.description" class="wb-input" rows="6" placeholder="详细描述/卖点/材质/注意事项" />
          <div class="wb-ep-hint">{{ form.description.length }} 字</div>
        </div>
      </WbCard>

      <WbCard title="包装尺寸与重量" style="margin-top: 14px;">
        <template #extra>
          <button
            class="wb-btn wb-btn--default wb-btn--sm"
            :disabled="dsLoading || !form.title.trim()"
            :title="form.title.trim() ? 'DeepSeek 根据标题估算长宽高 + 重量' : '请先填写标题'"
            @click="estimatePackageDims"
          >
            <i class="fa" :class="dsLoading ? 'fa-spinner fa-spin' : 'fa-magic'"></i>
            {{ dsLoading ? "估算中…" : "AI 估算 (DeepSeek)" }}
          </button>
          <span class="wb-badge" style="margin-left: 6px;">cm / kg</span>
        </template>
        <div class="wb-ep-row wb-ep-row--4">
          <div class="wb-ep-field">
            <label class="wb-label">长 (cm)</label>
            <input v-model.number="form.dim_length" type="number" class="wb-input" min="0" step="0.1" />
          </div>
          <div class="wb-ep-field">
            <label class="wb-label">宽 (cm)</label>
            <input v-model.number="form.dim_width" type="number" class="wb-input" min="0" step="0.1" />
          </div>
          <div class="wb-ep-field">
            <label class="wb-label">高 (cm)</label>
            <input v-model.number="form.dim_height" type="number" class="wb-input" min="0" step="0.1" />
          </div>
          <div class="wb-ep-field">
            <label class="wb-label">重量 (kg)</label>
            <input v-model.number="form.weight" type="number" class="wb-input" min="0" step="0.01" />
          </div>
        </div>
        <div class="wb-ep-hint">
          体积自动计算: <strong>{{ computedVolume || "—" }}</strong> cm³
          <span v-if="dsMsg" :style="{ color: dsMsg.err ? 'var(--wb2-danger)' : 'var(--wb2-success)', marginLeft: '10px' }">
            · {{ dsMsg.text }}
          </span>
        </div>
      </WbCard>

      <WbCard title="价格(仅首个尺码)" style="margin-top: 14px;">
        <div class="wb-ep-row">
          <div class="wb-ep-field">
            <label class="wb-label">标价 (basic)</label>
            <input v-model.number="form.price_basic" type="number" class="wb-input" min="0" step="0.01" />
          </div>
          <div class="wb-ep-field">
            <label class="wb-label">最终售价 (product)</label>
            <input v-model.number="form.price_product" type="number" class="wb-input" min="0" step="0.01" />
          </div>
        </div>
        <div class="wb-ep-hint">
          <i class="fa fa-info-circle"></i>
          多尺码差价/批量价格调整请使用"Legacy 完整版"或"采集发布 → 批量改价"。
        </div>
      </WbCard>
    </div>

    <!-- 右列:图片 + 变体矩阵 + 类目 -->
    <div>
      <WbCard title="商品图片">
        <template #extra>
          <label class="wb-btn wb-btn--primary wb-btn--sm" style="cursor: pointer;">
            <i class="fa" :class="uploadingImg ? 'fa-spinner fa-spin' : 'fa-upload'"></i>
            {{ uploadingImg ? "上传中…" : "上传图片" }}
            <input type="file" accept="image/*" multiple style="display: none;" @change="onUploadImages" />
          </label>
        </template>
        <div v-if="uploadErr" class="wb-alert wb-alert--danger" style="margin-bottom: 10px;">
          <i class="fa fa-exclamation-circle"></i><span>{{ uploadErr }}</span>
        </div>
        <div v-if="images.length === 0" class="wb-empty" style="padding: 20px;">
          <i class="fa fa-image"></i>
          <div class="title">暂无图片</div>
          <div class="desc">点击右上角"上传图片"按钮,或在原版里粘贴 WB 图床 URL</div>
        </div>
        <div v-else class="wb-ep-imgs">
          <div
            v-for="(src, i) in images"
            :key="i"
            class="wb-ep-img"
            :class="{ 'is-drag-over': dragOverIdx === i }"
            draggable="true"
            @dragstart="onDragStart(i, $event)"
            @dragover.prevent="dragOverIdx = i"
            @dragleave="dragOverIdx = -1"
            @drop.prevent="onDrop(i, $event)"
            @dragend="dragOverIdx = -1"
          >
            <img :src="src" />
            <span v-if="i === 0" class="wb-ep-img-main">主图</span>
            <div class="wb-ep-img-ops">
              <button v-if="i > 0" class="wb-ep-iop" title="设为主图" @click="setMainImg(i)">
                <i class="fa fa-star"></i>
              </button>
              <button v-if="i > 0" class="wb-ep-iop" title="上移" @click="moveImg(i, i - 1)">
                <i class="fa fa-arrow-up"></i>
              </button>
              <button v-if="i < images.length - 1" class="wb-ep-iop" title="下移" @click="moveImg(i, i + 1)">
                <i class="fa fa-arrow-down"></i>
              </button>
              <button class="wb-ep-iop wb-ep-iop--danger" title="删除" @click="removeImg(i)">
                <i class="fa fa-trash"></i>
              </button>
            </div>
          </div>
        </div>
        <p v-if="images.length" class="wb-ep-hint">
          <i class="fa fa-info-circle"></i>
          共 {{ images.length }} 张 · 支持拖拽排序 · 第 1 张为主图
        </p>
      </WbCard>

      <WbCard title="商品视频" style="margin-top: 14px;">
        <div class="wb-ep-row" style="grid-template-columns: 110px 1fr;">
          <div>
            <label class="wb-label">来源</label>
            <select v-model="video.primary" class="wb-input">
              <option value="card">WB 卡片</option>
              <option value="url">自定义 URL</option>
              <option value="upload">本地上传</option>
            </select>
          </div>
          <div>
            <label class="wb-label" v-if="video.primary === 'card'">候选 URL</label>
            <label class="wb-label" v-else-if="video.primary === 'url'">https:// URL</label>
            <label class="wb-label" v-else>本地文件</label>
            <select v-if="video.primary === 'card'" v-model.number="video.card_index" class="wb-input">
              <option v-if="!videoCardUrls.length" :value="0">(无候选链接)</option>
              <option v-for="(u, i) in videoCardUrls" :key="i" :value="i">#{{ i + 1 }} · {{ shortUrl(u) }}</option>
            </select>
            <input v-else-if="video.primary === 'url'" v-model="video.custom_url" class="wb-input" placeholder="https://..." />
            <div v-else style="display: flex; gap: 6px; align-items: center;">
              <span v-if="video.local_name" class="mono small" style="flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis;">
                {{ video.local_name }}
              </span>
              <span v-else class="small text-muted">未选择</span>
              <label class="wb-btn wb-btn--default wb-btn--sm" style="cursor: pointer;">
                <i class="fa" :class="uploadingVideo ? 'fa-spinner fa-spin' : 'fa-upload'"></i>
                {{ uploadingVideo ? "上传中…" : "选择并上传" }}
                <input type="file" accept="video/*" style="display: none;" @change="onUploadVideo" />
              </label>
            </div>
          </div>
        </div>
        <div v-if="videoErr" class="wb-alert wb-alert--danger" style="margin-top: 10px;">
          <i class="fa fa-exclamation-circle"></i><span>{{ videoErr }}</span>
        </div>
        <p class="wb-ep-hint">
          <i class="fa fa-info-circle"></i>
          "WB 卡片"模式使用接口返回的候选链接;"上传"模式文件保存在服务器 <code class="mono">wbweb/uploads/product_videos/</code>
        </p>
      </WbCard>

      <WbCard title="类目" style="margin-top: 14px;">
        <div v-if="item.subject_id || item.subject_name_zh" class="wb-ep-meta">
          <div><span class="k">类目 ID:</span> <span class="mono">{{ item.subject_id || "—" }}</span></div>
          <div><span class="k">中文名:</span> {{ item.subject_name_zh || item.subject_name || "—" }}</div>
          <div><span class="k">俄文名:</span> {{ item.subject_name || "—" }}</div>
        </div>
        <div v-else class="small text-muted">未设置类目。</div>
        <p class="wb-ep-hint">
          <i class="fa fa-info-circle"></i>
          类目修改会影响必填属性(charcs)结构,请在下方编辑必填属性或切到 Legacy 完整版。
        </p>
      </WbCard>

      <!-- 必填属性(charcs)动态表单 -->
      <WbCard title="必填属性 (charcs)" style="margin-top: 14px;">
        <template #extra>
          <button
            class="wb-btn wb-btn--ghost wb-btn--sm"
            :disabled="charcsLoading || !item.subject_id"
            @click="loadCharcs"
          >
            <i class="fa" :class="charcsLoading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i>
            {{ charcsList.length ? "重新加载" : "加载属性" }}
          </button>
        </template>
        <div v-if="!item.subject_id" class="small text-muted">
          未设置类目,无法加载必填属性。
        </div>
        <div v-else-if="charcsLoading" class="wb-empty" style="padding: 20px;">
          <i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div>
        </div>
        <div v-else-if="!charcsList.length" class="small text-muted">
          点击右上角"加载属性"从类目 <strong>{{ item.subject_id }}</strong> 拉取必填属性清单。
        </div>
        <div v-else class="wb-charcs-list">
          <div v-for="c in charcsList" :key="c.id" class="wb-charcs-item">
            <label class="wb-label">
              {{ c.name_zh || c.name }}
              <span v-if="c.required" style="color: var(--wb2-danger); margin-left: 4px;">*</span>
              <span class="mono text-muted" style="font-size: 10px; margin-left: 4px;">#{{ c.id }}</span>
              <span v-if="c.unit" class="small text-muted" style="margin-left: 4px;">({{ c.unit }})</span>
            </label>
            <div v-if="c.values && c.values.length" style="display: flex; gap: 4px; flex-wrap: wrap;">
              <select v-if="!c.multi" v-model="charcsValues[c.id]" class="wb-input" :style="{ maxWidth: '320px' }">
                <option value="">—</option>
                <option v-for="v in c.values" :key="v" :value="v">{{ v }}</option>
              </select>
              <input v-else
                :value="(charcsValues[c.id] || []).join(',')"
                @input="setMultiCharc(c.id, $event.target.value)"
                class="wb-input"
                placeholder="多个值用逗号分隔,来自候选列表"
              />
            </div>
            <input
              v-else
              v-model="charcsValues[c.id]"
              :type="c.number ? 'number' : 'text'"
              class="wb-input"
              :placeholder="c.popular ? ('常见:' + c.popular) : ''"
            />
          </div>
          <p class="wb-ep-hint">
            <i class="fa fa-info-circle"></i>
            点"保存"会把已填的属性合并到 <code class="mono">catalog_attrs_json</code>。未列出的旧属性会保留不变。
          </p>
        </div>
      </WbCard>

      <WbCard title="变体矩阵(尺码 / 库存 / 价格)" style="margin-top: 14px;">
        <template #extra>
          <button class="wb-btn wb-btn--ghost wb-btn--sm" :disabled="!sizes.length" @click="applyBulkBasic">
            按首行填充 basic
          </button>
          <button class="wb-btn wb-btn--ghost wb-btn--sm" :disabled="!sizes.length" @click="applyBulkProduct">
            按首行填充 product
          </button>
        </template>
        <div v-if="!sizes.length" class="small text-muted">暂无尺码数据。</div>
        <table v-else class="wb-table wb-table--sm wb-table--variants">
          <thead>
            <tr>
              <th>尺码</th>
              <th>chrtID</th>
              <th>barcode</th>
              <th>库存</th>
              <th>basic ¥</th>
              <th>product ¥</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(s, i) in sizes" :key="i">
              <td class="mono">{{ s.techSize || s.wb_size || "—" }}</td>
              <td class="mono small text-muted">{{ s.chrtID || s.chrt_id || "—" }}</td>
              <td>
                <input
                  v-model="s._barcode"
                  class="wb-input wb-input--cell mono"
                  :placeholder="((s.skus || [])[0] || '').toString() || '—'"
                />
              </td>
              <td>
                <input
                  v-model.number="s._stock"
                  type="number"
                  min="0"
                  class="wb-input wb-input--cell"
                />
              </td>
              <td>
                <input
                  v-model.number="s._basic"
                  type="number"
                  min="0"
                  step="0.01"
                  class="wb-input wb-input--cell"
                />
              </td>
              <td>
                <input
                  v-model.number="s._product"
                  type="number"
                  min="0"
                  step="0.01"
                  class="wb-input wb-input--cell"
                />
              </td>
            </tr>
          </tbody>
        </table>
        <p class="wb-ep-hint">
          <i class="fa fa-info-circle"></i>
          点"保存"会把改动回写到 <code class="mono">sizes_json</code>。
          单独发布到 WB 价格 / 库存需走"采集发布"的批量发布流程。
        </p>
      </WbCard>
    </div>
  </div>

  <p class="small text-muted" style="margin-top: 20px; text-align: center; max-width: 760px; margin-left: auto; margin-right: auto;">
    <i class="fa fa-info-circle"></i>
    本页支持:字段编辑 / DeepSeek 尺寸估算 / 图片上传与拖拽排序 / 变体矩阵价格&amp;库存编辑。
    视频上传、charcs 必填属性、批量尺码模板等请走
    <router-link :to="{ name: 'edit-product-legacy', query: { nm_id: nmId } }">Legacy 完整版</router-link>。
  </p>
</template>

<script setup>
import { reactive, ref, computed, onMounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";

const route = useRoute();
const router = useRouter();

const nmId = computed(() => String(route.query.nm_id || route.query.nm || "").trim());

const loading = ref(false);
const saving = ref(false);
const item = ref(null);
const msg = ref(null);

const form = reactive({
  title: "",
  brand: "",
  vendor_code: "",
  description: "",
  dim_length: null,
  dim_width: null,
  dim_height: null,
  weight: null,
  price_basic: null,
  price_product: null,
});

// ---- 图片列表(可编辑) ----
const images = ref([]); // string[]
const uploadingImg = ref(false);
const uploadErr = ref("");
const dragFromIdx = ref(-1);
const dragOverIdx = ref(-1);

// ---- 变体(可编辑) ----
const sizes = ref([]); // 带 _barcode / _stock / _basic / _product 的行

// ---- DeepSeek ----
const dsLoading = ref(false);
const dsMsg = ref(null);

// ---- Video ----
const video = reactive({
  primary: "card",
  card_index: 0,
  custom_url: "",
  local_name: "",
  mime: "",
});
const videoCardUrls = ref([]);
const uploadingVideo = ref(false);
const videoErr = ref("");

// ---- Charcs (必填属性) ----
const charcsLoading = ref(false);
const charcsList = ref([]); // [{id, name, name_zh, required, unit, values, multi, number, popular}]
const charcsValues = reactive({}); // id -> value | [values]

const title = computed(() => (nmId.value ? `编辑商品 · nm ${nmId.value}` : "编辑商品"));
const subtitle = computed(() =>
  item.value && item.value.title ? item.value.title : "标题 / 品牌 / 尺寸 / 价格 / 图片 / 变体矩阵",
);

const computedVolume = computed(() => {
  const l = Number(form.dim_length);
  const w = Number(form.dim_width);
  const h = Number(form.dim_height);
  if (!l || !w || !h) return 0;
  return Math.round(l * w * h);
});

function normalizeImages(raw) {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((x) => (typeof x === "string" ? x : x && (x.url || x.src)) || "")
    .filter(Boolean);
}

function normalizeSizes(rawSizes) {
  if (!Array.isArray(rawSizes)) return [];
  return rawSizes.map((s) => {
    const price = (s && typeof s === "object" && s.price) || {};
    const skus = Array.isArray(s && s.skus) ? s.skus : [];
    return {
      ...s,
      _barcode: skus[0] != null ? String(skus[0]) : "",
      _stock:
        s && (s.stock_qty != null ? s.stock_qty : s.amount != null ? s.amount : null),
      _basic: price.basic != null ? Number(price.basic) : null,
      _product: price.product != null ? Number(price.product) : null,
    };
  });
}

async function load() {
  if (!nmId.value) {
    msg.value = { err: true, text: "缺少 nm_id 参数" };
    return;
  }
  loading.value = true;
  msg.value = null;
  try {
    const data = await http.get("/api/collected-product", { query: { nm_id: nmId.value } });
    if (!data.ok || !data.item) throw new Error(data.error || "加载失败");
    item.value = data.item;
    const it = data.item;
    form.title = it.title || "";
    form.brand = it.brand || "";
    form.vendor_code = it.vendor_code || "";
    form.description = it.description || "";
    form.dim_length = it.dim_length ?? null;
    form.dim_width = it.dim_width ?? null;
    form.dim_height = it.dim_height ?? null;
    form.weight = it.weight ?? null;
    const first = (it.sizes_json || it.sizes || [])[0];
    if (first && first.price) {
      form.price_basic = first.price.basic ?? null;
      form.price_product = first.price.product ?? null;
    } else {
      form.price_basic = it.price_basic ?? null;
      form.price_product = it.price_product ?? null;
    }
    images.value = normalizeImages(it.images_json || it.images);
    sizes.value = normalizeSizes(it.sizes_json || it.sizes);

    // 视频
    videoCardUrls.value = Array.isArray(it.video_card_urls) ? it.video_card_urls.slice() : [];
    const pv = it.product_video_json && typeof it.product_video_json === "object" ? it.product_video_json : {};
    video.primary = ["card", "url", "upload"].includes(pv.primary) ? pv.primary : "card";
    video.card_index = Number(pv.card_index) || 0;
    video.custom_url = pv.custom_url != null ? String(pv.custom_url) : "";
    video.local_name = pv.local_name != null ? String(pv.local_name) : "";
    video.mime = pv.mime != null ? String(pv.mime) : "";

    // 预载已填的 charcs 值
    Object.keys(charcsValues).forEach((k) => delete charcsValues[k]);
    const existing = it.catalog_attrs_json && typeof it.catalog_attrs_json === "object" ? it.catalog_attrs_json : {};
    if (Array.isArray(existing.characteristics)) {
      for (const it2 of existing.characteristics) {
        if (!it2 || it2.id == null) continue;
        charcsValues[it2.id] = it2.value != null ? it2.value : "";
      }
    }
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    item.value = null;
  } finally {
    loading.value = false;
  }
}

// ---- 图片操作 ----
function moveImg(from, to) {
  if (to < 0 || to >= images.value.length) return;
  const arr = images.value.slice();
  const [x] = arr.splice(from, 1);
  arr.splice(to, 0, x);
  images.value = arr;
}
function setMainImg(i) {
  moveImg(i, 0);
}
function removeImg(i) {
  if (!confirm("删除这张图片?(保存后才会写回数据库)")) return;
  const arr = images.value.slice();
  arr.splice(i, 1);
  images.value = arr;
}
function onDragStart(i, e) {
  dragFromIdx.value = i;
  try {
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", String(i));
  } catch (err) {}
}
function onDrop(i) {
  const from = dragFromIdx.value;
  dragFromIdx.value = -1;
  dragOverIdx.value = -1;
  if (from < 0 || from === i) return;
  moveImg(from, i);
}

async function onUploadImages(ev) {
  const files = Array.from((ev.target && ev.target.files) || []);
  ev.target.value = "";
  if (!files.length) return;
  if (!nmId.value) {
    uploadErr.value = "请先保存商品以获取 nm_id";
    return;
  }
  uploadingImg.value = true;
  uploadErr.value = "";
  try {
    for (const f of files) {
      const fd = new FormData();
      fd.append("nm_id", nmId.value);
      fd.append("file", f);
      const data = await http.post("/api/product-image-upload", fd);
      if (data && data.ok && data.url) {
        images.value = [...images.value, data.url];
      } else {
        uploadErr.value = (data && data.error) || `上传失败:${f.name}`;
        break;
      }
    }
  } catch (e) {
    uploadErr.value = e.message || "上传异常";
  } finally {
    uploadingImg.value = false;
  }
}

// ---- 视频上传 ----
async function onUploadVideo(ev) {
  const file = (ev.target && ev.target.files && ev.target.files[0]) || null;
  ev.target.value = "";
  if (!file) return;
  if (!nmId.value) {
    videoErr.value = "请先保存商品以获取 nm_id";
    return;
  }
  uploadingVideo.value = true;
  videoErr.value = "";
  try {
    const fd = new FormData();
    fd.append("nm_id", nmId.value);
    fd.append("file", file);
    const data = await http.post("/api/product-video-upload", fd);
    if (!data.ok) throw new Error(data.error || "上传失败");
    video.local_name = data.filename || file.name;
    video.mime = data.mime || "";
    video.primary = "upload";
  } catch (e) {
    videoErr.value = e.message || "上传失败";
  } finally {
    uploadingVideo.value = false;
  }
}
function shortUrl(u) {
  if (!u) return "";
  const s = String(u);
  if (s.length < 44) return s;
  return s.slice(0, 28) + "…" + s.slice(-12);
}

// ---- Charcs ----
async function loadCharcs() {
  if (!item.value || !item.value.subject_id) return;
  charcsLoading.value = true;
  try {
    const data = await http.get("/api/wb/subject-charcs", {
      query: { subject_id: item.value.subject_id, locale: "zh" },
    });
    const raw = (data && (data.charcs || data.items || data.data)) || [];
    charcsList.value = (Array.isArray(raw) ? raw : []).map((c) => ({
      id: c.id ?? c.charcID ?? c.charcId,
      name: c.name || "",
      name_zh: c.name_zh || c.nameZh || c.name_cn || "",
      required: !!c.required,
      unit: c.unit || c.unitName || "",
      values: Array.isArray(c.values || c.variants) ? (c.values || c.variants) : [],
      multi: !!c.multi || !!(c.maxCount && c.maxCount > 1),
      number: (c.type === "number" || c.dataType === "number" || c.charcType === 4),
      popular: Array.isArray(c.popular) ? c.popular.slice(0, 3).join(" / ") : "",
    })).filter((c) => c.id != null);
  } catch (e) {
    charcsList.value = [];
  } finally {
    charcsLoading.value = false;
  }
}
function setMultiCharc(id, raw) {
  const arr = String(raw || "").split(/[,，]/).map((x) => x.trim()).filter(Boolean);
  charcsValues[id] = arr;
}
function buildCatalogAttrsJsonForSave() {
  // 合并已有属性 + 当前 charcsValues
  const existing = item.value.catalog_attrs_json && typeof item.value.catalog_attrs_json === "object"
    ? item.value.catalog_attrs_json
    : {};
  const existingChars = Array.isArray(existing.characteristics) ? existing.characteristics : [];
  const byId = {};
  for (const c of existingChars) {
    if (c && c.id != null) byId[String(c.id)] = { ...c };
  }
  for (const cid of Object.keys(charcsValues)) {
    const v = charcsValues[cid];
    if (v === "" || v == null) {
      delete byId[String(cid)];
      continue;
    }
    byId[String(cid)] = { id: Number(cid) || cid, value: v };
  }
  const merged = { ...existing, characteristics: Object.values(byId) };
  return merged;
}

// ---- 变体矩阵批量填充 ----
function applyBulkBasic() {
  const first = sizes.value[0];
  if (!first || first._basic == null) return;
  sizes.value = sizes.value.map((s, i) => (i === 0 ? s : { ...s, _basic: first._basic }));
}
function applyBulkProduct() {
  const first = sizes.value[0];
  if (!first || first._product == null) return;
  sizes.value = sizes.value.map((s, i) => (i === 0 ? s : { ...s, _product: first._product }));
}

// ---- DeepSeek 估算包装尺寸 ----
async function estimatePackageDims() {
  if (!form.title.trim()) return;
  dsLoading.value = true;
  dsMsg.value = null;
  try {
    const data = await http.post("/api/wb/estimate-package-dims", { title: form.title.trim() });
    if (!data.ok) throw new Error(data.error || "估算失败");
    // 接受 length / width / height / weight 等字段(DeepSeek 返回)
    if (data.length != null) form.dim_length = Number(data.length);
    if (data.width != null) form.dim_width = Number(data.width);
    if (data.height != null) form.dim_height = Number(data.height);
    if (data.weight != null) form.weight = Number(data.weight);
    dsMsg.value = { err: false, text: "已填充估算值,请检查并调整" };
  } catch (e) {
    dsMsg.value = { err: true, text: e.message || "估算失败" };
  } finally {
    dsLoading.value = false;
  }
}

function buildSizesForSave() {
  // 把编辑态的 _barcode / _stock / _basic / _product 回写到 sizes 里的 skus/stock/price
  return sizes.value.map((s) => {
    const clone = { ...s };
    // barcode -> skus[0]
    const bc = (s._barcode || "").trim();
    const skus = Array.isArray(clone.skus) ? clone.skus.slice() : [];
    if (bc) skus[0] = bc;
    else if (skus.length) skus[0] = skus[0];
    clone.skus = skus;
    // stock
    if (s._stock != null && s._stock !== "") clone.stock_qty = Number(s._stock);
    // price
    const price = Object.assign({}, clone.price || {});
    if (s._basic != null && s._basic !== "") price.basic = Number(s._basic);
    if (s._product != null && s._product !== "") price.product = Number(s._product);
    clone.price = price;
    // 清掉内部临时字段
    delete clone._barcode;
    delete clone._stock;
    delete clone._basic;
    delete clone._product;
    return clone;
  });
}

async function onSave() {
  if (!item.value) return;
  saving.value = true;
  msg.value = null;
  try {
    const sizesForSave = buildSizesForSave();
    const imagesForSave = images.value.map((url) => ({ url }));

    const payload = {
      nm_id: Number(nmId.value) || nmId.value,
      title: (form.title || "").slice(0, 500),
      brand: (form.brand || "").slice(0, 200),
      vendor_code: (form.vendor_code || "").slice(0, 256),
      description: form.description || "",
      dim_length: form.dim_length,
      dim_width: form.dim_width,
      dim_height: form.dim_height,
      weight: form.weight,
      volume: computedVolume.value || null,
      sizes_json: sizesForSave,
      images_json: imagesForSave,
    };
    if (form.price_basic != null && form.price_basic !== "") payload.price_basic = Number(form.price_basic);
    if (form.price_product != null && form.price_product !== "") payload.price_product = Number(form.price_product);
    payload.catalog_attrs_json = buildCatalogAttrsJsonForSave();
    if (item.value.subject_id) payload.subject_id = item.value.subject_id;
    if (item.value.subject_parent_id) payload.subject_parent_id = item.value.subject_parent_id;
    payload.product_video_json = {
      primary: video.primary,
      card_index: video.card_index,
      custom_url: video.custom_url,
      local_name: video.primary === "upload" ? video.local_name : "",
      mime: video.primary === "upload" ? video.mime : "",
    };

    const data = await http.post("/api/collected-product/save", payload);
    if (!data.ok) throw new Error(data.error || "保存失败");
    msg.value = { err: false, text: "保存成功" };
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "保存失败" };
  } finally {
    saving.value = false;
  }
}

watch(() => nmId.value, load);
onMounted(load);
</script>

<style scoped>
.wb-ep-grid {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 16px;
}
@media (max-width: 1100px) { .wb-ep-grid { grid-template-columns: 1fr; } }

.wb-ep-field { margin-bottom: 12px; }
.wb-ep-field:last-child { margin-bottom: 0; }

.wb-ep-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.wb-ep-row--4 {
  grid-template-columns: repeat(4, 1fr);
}
@media (max-width: 720px) {
  .wb-ep-row, .wb-ep-row--4 { grid-template-columns: 1fr; }
}

.wb-ep-hint {
  margin-top: 6px;
  font-size: 11.5px;
  color: var(--wb2-text-4);
}
.wb-ep-hint i.fa {
  margin-right: 3px;
}

.wb-ep-imgs {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
  gap: 8px;
}
.wb-ep-img {
  aspect-ratio: 1 / 1;
  border: 1px solid var(--wb2-border);
  border-radius: 8px;
  overflow: hidden;
  position: relative;
  background: var(--wb2-bg-subtle);
}
.wb-ep-img {
  cursor: grab;
  transition: transform 120ms ease, border-color 120ms ease;
}
.wb-ep-img:active { cursor: grabbing; }
.wb-ep-img.is-drag-over {
  border-color: var(--wb2-brand);
  transform: scale(1.04);
  box-shadow: 0 0 0 3px var(--wb2-brand-soft);
}
.wb-ep-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.wb-ep-img-main {
  position: absolute;
  left: 4px;
  top: 4px;
  background: var(--wb2-brand);
  color: #fff;
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
  font-weight: 600;
  pointer-events: none;
}
.wb-ep-img-ops {
  position: absolute;
  right: 4px;
  top: 4px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  opacity: 0;
  transition: opacity 120ms ease;
}
.wb-ep-img:hover .wb-ep-img-ops { opacity: 1; }
.wb-ep-iop {
  width: 22px;
  height: 22px;
  border: 0;
  border-radius: 5px;
  background: rgba(255, 255, 255, 0.92);
  color: var(--wb2-text-2);
  font-size: 10px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
}
.wb-ep-iop:hover {
  background: var(--wb2-brand);
  color: #fff;
}
.wb-ep-iop--danger:hover {
  background: var(--wb2-danger);
  color: #fff;
}

.wb-table--variants tbody td { padding: 4px 6px; }
.wb-input--cell {
  padding: 4px 6px;
  font-size: 12px;
  border-radius: 4px;
  border: 1px solid var(--wb2-border);
  width: 100%;
  min-width: 0;
  background: #fff;
}
.wb-input--cell:focus {
  outline: none;
  border-color: var(--wb2-brand);
  box-shadow: 0 0 0 2px var(--wb2-brand-soft);
}

.wb-charcs-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 520px;
  overflow-y: auto;
  padding-right: 4px;
}
.wb-charcs-item {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--wb2-bg-subtle);
  border: 1px solid var(--wb2-border);
}
.wb-charcs-item .wb-label {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
  margin-bottom: 6px;
  font-weight: 500;
}

.wb-ep-meta {
  font-size: 13px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.wb-ep-meta .k {
  color: var(--wb2-text-3);
  margin-right: 6px;
}

.wb-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}
.wb-table--sm thead th {
  background: var(--wb2-bg-subtle);
  padding: 6px 10px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--wb2-text-3);
  text-align: left;
}
.wb-table--sm tbody td {
  padding: 6px 10px;
  border-bottom: 1px solid var(--wb2-divider);
}
.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
.wb-empty {
  padding: 40px 20px;
  text-align: center;
  color: var(--wb2-text-3);
}
.wb-empty i.fa { font-size: 32px; display: block; margin-bottom: 8px; color: var(--wb2-text-4); }
.wb-empty .title { font-size: 14px; }
.wb-empty .desc { font-size: 12px; color: var(--wb2-text-4); margin-top: 4px; }
</style>
