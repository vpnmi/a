<template>
  <div class="wb-auth">
    <div class="wb-auth-bg">
      <div class="wb-auth-bg-blob wb-auth-bg-blob--a"></div>
      <div class="wb-auth-bg-blob wb-auth-bg-blob--b"></div>
    </div>

    <div class="wb-auth-panel">
      <div class="wb-auth-brand">
        <div class="wb-auth-logo">W</div>
        <div class="wb-auth-brand-name">
          WB 跨境 ERP
          <small>Wildberries · 俄罗斯跨境一站式管理</small>
        </div>
      </div>

      <div class="wb-auth-card">
        <div class="wb-auth-card-inner">
          <h2 class="wb-auth-title">欢迎回来</h2>
          <p class="wb-auth-sub">使用你的账号登录以继续</p>

          <form @submit.prevent="onSubmit" novalidate>
            <div style="margin-bottom: 14px;">
              <label class="wb-label" for="login-user">用户名</label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-user" />
                <input
                  id="login-user"
                  v-model="form.username"
                  class="wb-input wb-input--lg"
                  type="text"
                  autocomplete="username"
                  placeholder="请输入用户名"
                  required
                />
              </div>
            </div>
            <div style="margin-bottom: 16px;">
              <label class="wb-label" for="login-pwd">密码</label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-lock" />
                <input
                  id="login-pwd"
                  v-model="form.password"
                  class="wb-input wb-input--lg"
                  :type="showPwd ? 'text' : 'password'"
                  autocomplete="current-password"
                  placeholder="请输入密码"
                  required
                />
                <button
                  type="button"
                  class="wb-auth-pwd-toggle"
                  :title="showPwd ? '隐藏密码' : '显示密码'"
                  @click="showPwd = !showPwd"
                >
                  <i class="fa" :class="showPwd ? 'fa-eye-slash' : 'fa-eye'"></i>
                </button>
              </div>
            </div>

            <div v-if="session.error" class="wb-alert wb-alert--danger" style="margin-bottom: 14px;">
              <i class="fa fa-exclamation-circle"></i>
              <span>{{ session.error }}</span>
            </div>

            <button
              type="submit"
              class="wb-btn wb-btn--primary wb-btn--lg wb-btn--block"
              :disabled="session.loading"
            >
              <span v-if="session.loading"><i class="fa fa-spinner fa-spin"></i> 登录中…</span>
              <span v-else>登 录</span>
            </button>
          </form>

          <div class="wb-auth-footer">
            <span>还没有账号?</span>
            <router-link :to="{ name: 'register' }">立即注册</router-link>
          </div>
          <div v-if="registeredOk" class="wb-alert wb-alert--success" style="margin-top: 14px;">
            <i class="fa fa-check-circle"></i>
            <span>注册成功,请使用新账号登录</span>
          </div>
        </div>
      </div>

      <div class="wb-auth-copyright">© {{ year }} WB 跨境 ERP · 为跨境卖家提供高效采集、发布与运营</div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref, onMounted, computed } from "vue";
import { useRouter, useRoute } from "vue-router";
import { useSessionStore } from "../../stores/session";

const router = useRouter();
const route = useRoute();
const session = useSessionStore();

const form = reactive({ username: "", password: "" });
const showPwd = ref(false);
const year = new Date().getFullYear();
const registeredOk = computed(() => String(route.query.registered || "") === "1");

onMounted(() => {
  session.error = "";
});

async function onSubmit() {
  if (!form.username.trim() || !form.password) {
    session.error = "请填写用户名和密码";
    return;
  }
  const r = await session.login(form.username.trim(), form.password);
  if (r.ok) {
    const next = (route.query && route.query.next) || "/";
    router.replace(typeof next === "string" ? next : "/");
  }
}
</script>

<style scoped>
.wb-auth {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  position: relative;
  background:
    radial-gradient(80% 60% at 20% 10%, #efeaff 0%, transparent 60%),
    radial-gradient(80% 60% at 80% 100%, #f5f0ff 0%, transparent 60%),
    linear-gradient(180deg, #fbfaff 0%, #f4f5f9 100%);
  overflow: hidden;
}

.wb-auth-bg {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}
.wb-auth-bg-blob {
  position: absolute;
  width: 560px;
  height: 560px;
  border-radius: 50%;
  filter: blur(60px);
  opacity: 0.35;
}
.wb-auth-bg-blob--a {
  top: -160px;
  left: -120px;
  background: radial-gradient(circle, #8170ff 0%, transparent 70%);
}
.wb-auth-bg-blob--b {
  bottom: -180px;
  right: -140px;
  background: radial-gradient(circle, #a894ff 0%, transparent 70%);
}

.wb-auth-panel {
  position: relative;
  z-index: 1;
  width: 100%;
  max-width: 440px;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.wb-auth-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 24px;
}
.wb-auth-logo {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: var(--wb2-brand-grad);
  color: #fff;
  font-size: 20px;
  font-weight: 800;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: var(--wb2-shadow-brand);
}
.wb-auth-brand-name {
  font-size: 18px;
  font-weight: 700;
  color: var(--wb2-text-1);
  line-height: 1.15;
}
.wb-auth-brand-name small {
  display: block;
  font-size: 11px;
  color: var(--wb2-text-3);
  font-weight: 500;
  margin-top: 2px;
}

.wb-auth-card {
  width: 100%;
  background: #fff;
  border-radius: 16px;
  box-shadow: 0 20px 60px rgba(76, 58, 220, 0.14), 0 2px 6px rgba(17, 24, 39, 0.04);
  border: 1px solid rgba(109, 91, 255, 0.08);
  position: relative;
  overflow: hidden;
}
.wb-auth-card::before {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  top: 0;
  height: 4px;
  background: var(--wb2-brand-grad);
}

.wb-auth-card-inner {
  padding: 34px 34px 28px;
}

.wb-auth-title {
  font-size: 22px;
  font-weight: 700;
  color: var(--wb2-text-1);
  margin: 0 0 4px;
}
.wb-auth-sub {
  font-size: 13px;
  color: var(--wb2-text-3);
  margin: 0 0 22px;
}

.wb-auth-input-wrap {
  position: relative;
}
.wb-auth-input-wrap > .wb-input {
  padding-left: 38px;
  padding-right: 38px;
}
.wb-auth-input-wrap > i.fa {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--wb2-text-4);
  font-size: 14px;
}
.wb-auth-pwd-toggle {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  width: 32px;
  height: 32px;
  border: 0;
  background: transparent;
  color: var(--wb2-text-4);
  cursor: pointer;
  border-radius: 6px;
}
.wb-auth-pwd-toggle:hover {
  background: var(--wb2-bg-hover);
  color: var(--wb2-text-1);
}

.wb-auth-footer {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--wb2-divider);
  text-align: center;
  font-size: 13px;
  color: var(--wb2-text-3);
}
.wb-auth-footer a {
  color: var(--wb2-brand);
  margin-left: 4px;
  font-weight: 600;
}

.wb-auth-copyright {
  margin-top: 22px;
  font-size: 12px;
  color: var(--wb2-text-4);
  text-align: center;
}
</style>
