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
          <small>创建你的账号</small>
        </div>
      </div>

      <div class="wb-auth-card">
        <div class="wb-auth-card-inner">
          <h2 class="wb-auth-title">注册新账号</h2>
          <p class="wb-auth-sub">填写下面的信息开始使用 WB 跨境 ERP</p>

          <form @submit.prevent="onSubmit" novalidate>
            <div style="margin-bottom: 12px;">
              <label class="wb-label" for="reg-u">用户名 <span style="color: var(--wb2-danger);">*</span></label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-user"></i>
                <input id="reg-u" v-model="form.username" class="wb-input wb-input--lg" type="text" placeholder="3–32 位,字母数字下划线" autocomplete="username" />
              </div>
            </div>
            <div style="margin-bottom: 12px;">
              <label class="wb-label" for="reg-d">昵称</label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-id-card-o"></i>
                <input id="reg-d" v-model="form.display_name" class="wb-input wb-input--lg" type="text" placeholder="(可选)显示用的名字" autocomplete="nickname" />
              </div>
            </div>
            <div style="margin-bottom: 12px;">
              <label class="wb-label" for="reg-e">邮箱</label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-envelope-o"></i>
                <input id="reg-e" v-model="form.email" class="wb-input wb-input--lg" type="email" placeholder="(可选)用于找回密码" autocomplete="email" />
              </div>
            </div>
            <div style="margin-bottom: 12px;">
              <label class="wb-label" for="reg-p">密码 <span style="color: var(--wb2-danger);">*</span></label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-lock"></i>
                <input id="reg-p" v-model="form.password" class="wb-input wb-input--lg" :type="showPwd ? 'text' : 'password'" placeholder="至少 6 位" autocomplete="new-password" minlength="6" />
                <button type="button" class="wb-auth-pwd-toggle" @click="showPwd = !showPwd"><i class="fa" :class="showPwd ? 'fa-eye-slash' : 'fa-eye'"></i></button>
              </div>
            </div>
            <div style="margin-bottom: 16px;">
              <label class="wb-label" for="reg-p2">确认密码 <span style="color: var(--wb2-danger);">*</span></label>
              <div class="wb-auth-input-wrap">
                <i class="fa fa-lock"></i>
                <input id="reg-p2" v-model="form.password2" class="wb-input wb-input--lg" :type="showPwd ? 'text' : 'password'" placeholder="再次输入密码" autocomplete="new-password" />
              </div>
            </div>

            <div v-if="error" class="wb-alert wb-alert--danger" style="margin-bottom: 14px;">
              <i class="fa fa-exclamation-circle"></i>
              <span>{{ error }}</span>
            </div>

            <button type="submit" class="wb-btn wb-btn--primary wb-btn--lg wb-btn--block" :disabled="loading">
              <span v-if="loading"><i class="fa fa-spinner fa-spin"></i> 注册中…</span>
              <span v-else>创建账号</span>
            </button>
          </form>

          <div class="wb-auth-footer">
            <span>已有账号?</span>
            <router-link :to="{ name: 'login' }">立即登录</router-link>
          </div>
        </div>
      </div>

      <div class="wb-auth-copyright">© {{ year }} WB 跨境 ERP</div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { http } from "../../api/http";

const router = useRouter();
const form = reactive({
  username: "",
  display_name: "",
  email: "",
  password: "",
  password2: "",
});
const showPwd = ref(false);
const loading = ref(false);
const error = ref("");
const year = new Date().getFullYear();

async function onSubmit() {
  error.value = "";
  if (!form.username.trim() || !form.password) {
    error.value = "请填写用户名和密码";
    return;
  }
  if (form.password !== form.password2) {
    error.value = "两次密码不一致";
    return;
  }
  if (form.password.length < 6) {
    error.value = "密码至少 6 位";
    return;
  }
  loading.value = true;
  try {
    const data = await http.post("/api/auth/register", {
      username: form.username.trim(),
      password: form.password,
      email: form.email.trim() || undefined,
      display_name: form.display_name.trim() || undefined,
    });
    if (data && data.ok) {
      router.replace({ name: "login", query: { registered: "1" } });
    } else {
      error.value = (data && data.error) || "注册失败";
    }
  } catch (e) {
    error.value = e.message || "网络错误";
  } finally {
    loading.value = false;
  }
}
</script>

<style scoped>
/* 复用 LoginView 的样式,但这里也单独写一份避免跨组件依赖 */
.wb-auth { min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 24px; position: relative; background: radial-gradient(80% 60% at 20% 10%, #efeaff 0%, transparent 60%), radial-gradient(80% 60% at 80% 100%, #f5f0ff 0%, transparent 60%), linear-gradient(180deg, #fbfaff 0%, #f4f5f9 100%); overflow: hidden; }
.wb-auth-bg { position: absolute; inset: 0; pointer-events: none; overflow: hidden; }
.wb-auth-bg-blob { position: absolute; width: 560px; height: 560px; border-radius: 50%; filter: blur(60px); opacity: 0.35; }
.wb-auth-bg-blob--a { top: -160px; left: -120px; background: radial-gradient(circle, #8170ff 0%, transparent 70%); }
.wb-auth-bg-blob--b { bottom: -180px; right: -140px; background: radial-gradient(circle, #a894ff 0%, transparent 70%); }
.wb-auth-panel { position: relative; z-index: 1; width: 100%; max-width: 480px; display: flex; flex-direction: column; align-items: center; }
.wb-auth-brand { display: flex; align-items: center; gap: 12px; margin-bottom: 24px; }
.wb-auth-logo { width: 44px; height: 44px; border-radius: 10px; background: var(--wb2-brand-grad); color: #fff; font-size: 20px; font-weight: 800; display: inline-flex; align-items: center; justify-content: center; box-shadow: var(--wb2-shadow-brand); }
.wb-auth-brand-name { font-size: 18px; font-weight: 700; color: var(--wb2-text-1); line-height: 1.15; }
.wb-auth-brand-name small { display: block; font-size: 11px; color: var(--wb2-text-3); font-weight: 500; margin-top: 2px; }
.wb-auth-card { width: 100%; background: #fff; border-radius: 16px; box-shadow: 0 20px 60px rgba(76, 58, 220, 0.14), 0 2px 6px rgba(17, 24, 39, 0.04); border: 1px solid rgba(109, 91, 255, 0.08); position: relative; overflow: hidden; }
.wb-auth-card::before { content: ""; position: absolute; left: 0; right: 0; top: 0; height: 4px; background: var(--wb2-brand-grad); }
.wb-auth-card-inner { padding: 30px 34px 26px; }
.wb-auth-title { font-size: 22px; font-weight: 700; color: var(--wb2-text-1); margin: 0 0 4px; }
.wb-auth-sub { font-size: 13px; color: var(--wb2-text-3); margin: 0 0 20px; }
.wb-auth-input-wrap { position: relative; }
.wb-auth-input-wrap > .wb-input { padding-left: 38px; padding-right: 38px; }
.wb-auth-input-wrap > i.fa { position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--wb2-text-4); font-size: 14px; }
.wb-auth-pwd-toggle { position: absolute; right: 6px; top: 50%; transform: translateY(-50%); width: 32px; height: 32px; border: 0; background: transparent; color: var(--wb2-text-4); cursor: pointer; border-radius: 6px; }
.wb-auth-pwd-toggle:hover { background: var(--wb2-bg-hover); color: var(--wb2-text-1); }
.wb-auth-footer { margin-top: 20px; padding-top: 16px; border-top: 1px solid var(--wb2-divider); text-align: center; font-size: 13px; color: var(--wb2-text-3); }
.wb-auth-footer a { color: var(--wb2-brand); margin-left: 4px; font-weight: 600; }
.wb-auth-copyright { margin-top: 22px; font-size: 12px; color: var(--wb2-text-4); text-align: center; }
</style>
