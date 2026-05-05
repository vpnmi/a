import { defineStore } from "pinia";
import { http, auth } from "../api/http";

export const useSessionStore = defineStore("session", {
  state: () => ({
    user: null,
    loading: false,
    loaded: false,
    error: "",
  }),
  getters: {
    isAuthed: (s) => !!auth.getToken(),
    isAdmin: (s) => !!(s.user && (s.user.is_admin || s.user.role === "admin")),
    displayName: (s) =>
      (s.user && (s.user.display_name || s.user.nickname || s.user.username)) || "未登录",
    initial: (s) => {
      const n = (s.user && (s.user.display_name || s.user.username)) || "";
      if (!n) return "U";
      const ch = n.trim().charAt(0);
      return ch.toUpperCase();
    },
  },
  actions: {
    async login(username, password) {
      this.loading = true;
      this.error = "";
      try {
        const data = await http.post("/api/auth/login", { username, password });
        if (data && data.ok && data.token) {
          auth.setToken(data.token);
          this.user = data.user || null;
          this.loaded = true;
          return { ok: true };
        }
        throw new Error((data && data.error) || "登录失败");
      } catch (e) {
        this.error = e.message || "登录失败";
        return { ok: false, error: this.error };
      } finally {
        this.loading = false;
      }
    },
    async loadProfile({ force = false } = {}) {
      if (!auth.getToken()) {
        this.user = null;
        this.loaded = true;
        return;
      }
      if (this.loaded && !force) return;
      this.loading = true;
      try {
        const data = await http.get("/api/auth/me");
        this.user = data && (data.user || data);
        this.loaded = true;
      } catch (e) {
        if (e.status === 401) {
          auth.clear();
          this.user = null;
        }
      } finally {
        this.loading = false;
      }
    },
    async logout() {
      try {
        await http.post("/api/auth/logout", {});
      } catch (e) {}
      auth.clear();
      this.user = null;
      this.loaded = true;
    },
  },
});
