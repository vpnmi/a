import { defineStore } from "pinia";

const COLLAPSE_KEY = "wb_spa_sidebar_collapsed";

export const useUiStore = defineStore("ui", {
  state: () => ({
    sidebarCollapsed: false,
  }),
  actions: {
    restore() {
      try {
        this.sidebarCollapsed = localStorage.getItem(COLLAPSE_KEY) === "1";
      } catch (e) {}
    },
    toggleSidebar() {
      this.sidebarCollapsed = !this.sidebarCollapsed;
      try {
        localStorage.setItem(COLLAPSE_KEY, this.sidebarCollapsed ? "1" : "0");
      } catch (e) {}
    },
  },
});
