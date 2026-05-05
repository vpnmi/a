<template>
  <div class="wb-cat-picker">
    <div class="wb-cat-picker-trigger">
      <button type="button" class="wb-btn wb-btn--default wb-btn--sm" @click="openPanel">
        <i class="fa fa-sitemap"></i>
        类目筛选
        <span v-if="selectedLeafIds.length" class="wb-badge wb-badge--brand" style="margin-left: 4px;">
          {{ selectedLeafIds.length }}
        </span>
      </button>
      <button v-if="selectedLeafIds.length" type="button" class="wb-btn wb-btn--ghost wb-btn--sm" @click="clearAll">
        <i class="fa fa-times"></i> 清除
      </button>
    </div>

    <div class="wb-cat-chips" v-if="selectedChips.length">
      <span
        v-for="c in selectedChips"
        :key="c.id"
        class="wb-cat-chip"
      >
        {{ c.name }}
        <i class="fa fa-times" @click="removeLeaf(c.id)"></i>
      </span>
    </div>

    <!-- 面板 -->
    <div v-if="open" class="wb-cat-overlay" @click.self="open = false">
      <div class="wb-cat-panel">
        <div class="wb-cat-panel-head">
          <div class="wb-cat-search">
            <i class="fa fa-search"></i>
            <input v-model="search" placeholder="按关键字搜索类目 (中文)" @keyup.enter="doSearch" />
            <button v-if="search" class="wb-cat-clear" @click="search = ''; searchResult = []"><i class="fa fa-times"></i></button>
          </div>
          <button type="button" class="wb-btn wb-btn--ghost wb-btn--sm" @click="open = false">
            <i class="fa fa-times"></i> 关闭
          </button>
        </div>

        <!-- 面包屑 -->
        <div v-if="!searchResult.length" class="wb-cat-bc">
          <button
            v-for="(c, i) in crumbs"
            :key="i"
            class="wb-cat-bc-item"
            :class="{ 'is-last': i === crumbs.length - 1 }"
            @click="jumpTo(i)"
          >
            {{ c.name }}
            <i v-if="i < crumbs.length - 1" class="fa fa-angle-right"></i>
          </button>
        </div>

        <div class="wb-cat-panel-body">
          <!-- 搜索结果 -->
          <div v-if="searchResult.length" class="wb-cat-list">
            <div
              v-for="n in searchResult"
              :key="n.id"
              class="wb-cat-item"
              :class="{ 'is-leaf': n.is_leaf, 'is-checked': pickedSet.has(n.id) }"
              @click="n.is_leaf ? toggleLeaf(n.id, n) : gotoNode(n)"
            >
              <input v-if="n.is_leaf" type="checkbox" :checked="pickedSet.has(n.id)" @click.stop="toggleLeaf(n.id, n)" />
              <span class="name">{{ n.name_zh || n.name }}</span>
              <span v-if="n.breadcrumb" class="bc">{{ n.breadcrumb }}</span>
              <i v-if="!n.is_leaf" class="fa fa-angle-right"></i>
            </div>
          </div>

          <!-- 正常浏览 -->
          <div v-else class="wb-cat-list">
            <div v-if="loading" class="wb-empty">
              <i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div>
            </div>
            <div v-else-if="!children.length" class="wb-empty">
              <i class="fa fa-inbox"></i><div class="title">暂无子类目</div>
            </div>
            <div
              v-for="n in children"
              :key="n.id"
              class="wb-cat-item"
              :class="{ 'is-leaf': n.is_leaf, 'is-checked': pickedSet.has(n.id) }"
              @click="n.is_leaf ? toggleLeaf(n.id, n) : gotoNode(n)"
            >
              <input v-if="n.is_leaf" type="checkbox" :checked="pickedSet.has(n.id)" @click.stop="toggleLeaf(n.id, n)" />
              <span class="name">{{ n.name_zh || n.name }}</span>
              <span v-if="!n.is_leaf" class="children-count">›</span>
            </div>
          </div>
        </div>

        <div class="wb-cat-panel-foot">
          <span class="small text-muted">已选 {{ selectedLeafIds.length }} 个叶子类目</span>
          <div style="flex: 1 1 auto;"></div>
          <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="clearAll">清空</button>
          <button class="wb-btn wb-btn--primary wb-btn--sm" @click="onApply">应用 ({{ selectedLeafIds.length }})</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch } from "vue";
import { http } from "../api/http";

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
});
const emit = defineEmits(["update:modelValue", "apply"]);

const open = ref(false);
const loading = ref(false);
const children = ref([]);
const crumbs = ref([{ id: null, name: "根类目" }]);
const search = ref("");
const searchResult = ref([]);

// 本地选中(面板打开时可多选,点"应用"才 emit 出去)
const picked = ref(new Set(props.modelValue.map(Number)));
// 叶子 -> {id, name}
const leafNames = reactive({});

watch(() => props.modelValue, (v) => {
  picked.value = new Set((v || []).map(Number));
});

const pickedSet = computed(() => picked.value);

const selectedLeafIds = computed(() => Array.from(picked.value));
const selectedChips = computed(() =>
  Array.from(picked.value).map((id) => ({ id, name: leafNames[id] || `#${id}` })),
);

function openPanel() {
  open.value = true;
  if (!children.value.length) loadChildren(null);
}

async function loadChildren(parentId) {
  loading.value = true;
  try {
    const data = await http.get("/api/wb/content/object-all", {
      query: parentId != null ? { parent_id: parentId } : {},
    });
    const items = (data && (data.items || data.children || data.data)) || [];
    children.value = items.map((n) => ({
      id: n.id ?? n.subjectId ?? n.subject_id,
      name: n.name || n.displayName || "",
      name_zh: n.name_zh || n.nameZh || n.name_cn || "",
      is_leaf: !!(n.is_leaf || n.isLeaf || n.leaf),
    }));
  } catch (e) {
    children.value = [];
  } finally {
    loading.value = false;
  }
}

function gotoNode(n) {
  crumbs.value.push({ id: n.id, name: n.name_zh || n.name });
  loadChildren(n.id);
}

function jumpTo(i) {
  crumbs.value = crumbs.value.slice(0, i + 1);
  const target = crumbs.value[i];
  loadChildren(target.id);
}

function toggleLeaf(id, n) {
  const s = new Set(picked.value);
  const nid = Number(id);
  if (s.has(nid)) s.delete(nid);
  else {
    s.add(nid);
    if (n) leafNames[nid] = n.name_zh || n.name;
  }
  picked.value = s;
}

function removeLeaf(id) {
  const s = new Set(picked.value);
  s.delete(Number(id));
  picked.value = s;
  // 立即生效
  emit("update:modelValue", Array.from(s));
  emit("apply", Array.from(s));
}

function clearAll() {
  picked.value = new Set();
  emit("update:modelValue", []);
  emit("apply", []);
}

function onApply() {
  emit("update:modelValue", Array.from(picked.value));
  emit("apply", Array.from(picked.value));
  open.value = false;
}

async function doSearch() {
  const q = search.value.trim();
  if (!q) {
    searchResult.value = [];
    return;
  }
  loading.value = true;
  try {
    const data = await http.get("/api/wb/subject-catalog/search", {
      query: { q, limit: 100 },
    });
    const items = (data && data.items) || [];
    searchResult.value = items.map((n) => ({
      id: n.id ?? n.subject_id,
      name: n.name || "",
      name_zh: n.name_zh || n.nameZh || "",
      is_leaf: !!(n.is_leaf || n.leaf),
      breadcrumb: n.breadcrumb || n.path || "",
    }));
  } catch (e) {
    searchResult.value = [];
  } finally {
    loading.value = false;
  }
}
</script>

<style scoped>
.wb-cat-picker-trigger {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}
.wb-cat-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.wb-cat-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  background: var(--wb2-brand-soft);
  color: var(--wb2-brand-active);
}
.wb-cat-chip i.fa {
  cursor: pointer;
  font-size: 10px;
  opacity: 0.6;
}
.wb-cat-chip i.fa:hover {
  opacity: 1;
  color: var(--wb2-danger);
}

.wb-cat-overlay {
  position: fixed;
  inset: 0;
  background: rgba(17, 24, 39, 0.4);
  z-index: 1050;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px;
}
.wb-cat-panel {
  width: min(720px, 100%);
  max-height: 78vh;
  background: #fff;
  border-radius: 14px;
  box-shadow: var(--wb2-shadow-lg);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.wb-cat-panel-head {
  padding: 14px 16px;
  border-bottom: 1px solid var(--wb2-border);
  display: flex;
  align-items: center;
  gap: 10px;
}
.wb-cat-search {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  background: var(--wb2-bg-subtle);
  border-radius: 8px;
  padding: 6px 10px;
  border: 1px solid var(--wb2-border);
}
.wb-cat-search i.fa-search { color: var(--wb2-text-4); margin-right: 6px; }
.wb-cat-search input { flex: 1 1 auto; border: 0; background: transparent; outline: none; font-size: 13px; }
.wb-cat-clear {
  border: 0; background: transparent; color: var(--wb2-text-4); cursor: pointer;
}

.wb-cat-bc {
  padding: 8px 16px;
  font-size: 12px;
  color: var(--wb2-text-3);
  background: var(--wb2-bg-subtle);
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}
.wb-cat-bc-item {
  border: 0;
  background: transparent;
  color: var(--wb2-text-3);
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.wb-cat-bc-item:hover { background: var(--wb2-bg-hover); color: var(--wb2-text-1); }
.wb-cat-bc-item.is-last { color: var(--wb2-brand); font-weight: 600; }

.wb-cat-panel-body {
  flex: 1 1 auto;
  overflow-y: auto;
  min-height: 200px;
  padding: 6px;
}
.wb-cat-list {
  display: flex;
  flex-direction: column;
}
.wb-cat-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
}
.wb-cat-item:hover { background: var(--wb2-bg-hover); }
.wb-cat-item.is-checked { background: var(--wb2-brand-soft); color: var(--wb2-brand-active); }
.wb-cat-item .name { flex: 1 1 auto; }
.wb-cat-item .bc { font-size: 11px; color: var(--wb2-text-4); }
.wb-cat-item .children-count { color: var(--wb2-text-4); }

.wb-cat-panel-foot {
  padding: 10px 14px;
  border-top: 1px solid var(--wb2-border);
  display: flex;
  align-items: center;
  gap: 8px;
}

.wb-empty {
  padding: 40px 0;
  text-align: center;
  color: var(--wb2-text-3);
}
.wb-empty i.fa { font-size: 28px; color: var(--wb2-text-4); margin-bottom: 8px; display: block; }
.wb-empty .title { font-size: 13px; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
</style>
