import { createRouter, createWebHistory } from "vue-router";
import WbShellLayout from "../layouts/WbShellLayout.vue";
import WorkbenchView from "../views/workbench/WorkbenchView.vue";
import LoginView from "../views/auth/LoginView.vue";
import { auth } from "../api/http";

// 懒加载 —— 按需加载各业务页
const DashboardView = () => import("../views/dashboard/DashboardView.vue");
const DataAnalysisView = () => import("../views/analytics/DataAnalysisView.vue");
const SettingsView = () => import("../views/settings/SettingsView.vue");
const FbsOrdersView = () => import("../views/fbs/FbsOrdersView.vue");
const AllProductsView = () => import("../views/products/AllProductsView.vue");
const SelectionMarketView = () => import("../views/selection/SelectionMarketView.vue");
const SeerfarSelectionView = () => import("../views/selection/SeerfarSelectionView.vue");
const CommunicationsView = () => import("../views/communications/CommunicationsView.vue");
const FbwSuppliesView = () => import("../views/fbw/FbwSuppliesView.vue");
const PromotionView = () => import("../views/promotion/PromotionView.vue");
const CollectedProductsView = () => import("../views/collected/CollectedProductsView.vue");
const ExcelTasksView = () => import("../views/collected/ExcelTasksView.vue");
const EditProductView = () => import("../views/products/EditProductView.vue");
const LegacyIframeView = () => import("../views/legacy/LegacyIframeView.vue");
const RegisterView = () => import("../views/auth/RegisterView.vue");

const routes = [
  { path: "/login", name: "login", component: LoginView, meta: { public: true, title: "登录" } },
  { path: "/register", name: "register", component: RegisterView, meta: { public: true, title: "注册" } },
  {
    path: "/",
    component: WbShellLayout,
    children: [
      { path: "", name: "workbench", component: WorkbenchView, meta: { title: "首页", crumb: "首页" } },
      { path: "dashboard", name: "dashboard", component: DashboardView, meta: { title: "数据看板", crumb: "数据看板" } },
      {
        path: "data-analysis",
        name: "data-analysis",
        component: LegacyIframeView,
        meta: { legacySrc: "/data-analysis.html", flush: true, title: "数据分析", crumb: "数据分析" },
      },
      { path: "settings", name: "settings", component: SettingsView, meta: { title: "全局设置", crumb: "全局设置" } },
      { path: "fbs-orders", name: "fbs-orders", component: FbsOrdersView, meta: { title: "订单管理", crumb: "订单管理" } },
      {
        path: "all-products",
        name: "all-products",
        component: LegacyIframeView,
        meta: { legacySrc: "/all-products.html", flush: true, title: "商品管理", crumb: "商品管理" },
      },
      {
        path: "selection-market",
        name: "selection-market",
        component: LegacyIframeView,
        meta: { legacySrc: "/selection-market.html", flush: true, title: "选品市场", crumb: "选品市场" },
      },
      { path: "selection-seerfar", name: "selection-seerfar", component: SeerfarSelectionView, meta: { title: "第三方选品", crumb: "第三方选品 (Seerfar)" } },
      { path: "communications", name: "communications", component: CommunicationsView, meta: { title: "客户沟通", crumb: "客户沟通" } },
      { path: "fbw-supplies", name: "fbw-supplies", component: FbwSuppliesView, meta: { title: "FBW 供应", crumb: "FBW 供应" } },
      { path: "promotion", name: "promotion", component: PromotionView, meta: { title: "市场营销与推广", crumb: "市场营销与推广" } },
      {
        path: "collected-products",
        name: "collected-products",
        component: LegacyIframeView,
        meta: { legacySrc: "/collected-products.html", flush: true, title: "采集发布", crumb: "采集发布" },
      },
      { path: "excel-tasks", name: "excel-tasks", component: ExcelTasksView, meta: { title: "批量任务", crumb: "批量任务中心" } },
      { path: "edit-product", name: "edit-product", component: EditProductView, meta: { title: "编辑商品", crumb: "编辑商品" } },

      // Legacy 应急入口 —— 每个已迁移页都保留 legacy 逃生门
      {
        path: "legacy/selection-market",
        name: "selection-market-legacy",
        component: LegacyIframeView,
        meta: { legacySrc: "/selection-market.html", flush: true, title: "选品市场(legacy)", crumb: "选品市场 · legacy" },
      },
      {
        path: "legacy/collected-products",
        name: "collected-products-legacy",
        component: LegacyIframeView,
        meta: { legacySrc: "/collected-products.html", flush: true, title: "采集发布(legacy)", crumb: "采集发布 · legacy" },
      },
      {
        path: "legacy/edit-product",
        name: "edit-product-legacy",
        component: LegacyIframeView,
        meta: { legacyBase: "/edit-product.html", legacyQuery: true, flush: true, title: "编辑商品(legacy)", crumb: "编辑商品 · legacy" },
      },
      {
        path: "legacy/all-products",
        name: "all-products-legacy",
        component: LegacyIframeView,
        meta: { legacySrc: "/all-products.html", flush: true, title: "商品管理(legacy)", crumb: "商品管理 · legacy" },
      },
      {
        path: "legacy/fbs-orders",
        name: "fbs-orders-legacy",
        component: LegacyIframeView,
        meta: { legacySrc: "/fbs-orders.html", flush: true, title: "订单管理(legacy)", crumb: "订单管理 · legacy" },
      },
      {
        path: "legacy/settings",
        name: "settings-legacy",
        component: LegacyIframeView,
        meta: { legacySrc: "/settings.html", flush: true, title: "全局设置(legacy)", crumb: "全局设置 · legacy" },
      },
      {
        path: "legacy/data-analysis",
        name: "data-analysis-legacy",
        component: LegacyIframeView,
        meta: { legacySrc: "/data-analysis.html", flush: true, title: "数据分析(legacy)", crumb: "数据分析 · legacy" },
      },
    ],
  },
  { path: "/:pathMatch(.*)*", redirect: "/" },
];

const router = createRouter({
  history: createWebHistory("/app/"),
  routes,
});

router.beforeEach((to) => {
  const isPublic = !!(to.meta && to.meta.public);
  if (isPublic) return true;
  const authed = !!auth.getToken();
  if (!authed) {
    return { name: "login", query: { next: to.fullPath } };
  }
  return true;
});

router.afterEach((to) => {
  const base = "WB 跨境 ERP";
  document.title = to.meta && to.meta.title ? `${to.meta.title} · ${base}` : base;
});

export default router;
