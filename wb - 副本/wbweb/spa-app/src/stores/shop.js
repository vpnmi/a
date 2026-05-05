import { defineStore } from "pinia";
import { http } from "../api/http";

const SHOP_KEY = "wb_global_shop_sid";
const WH_KEY = "wb_global_warehouse_id";

export const useShopStore = defineStore("shop", {
  state: () => ({
    shops: [],
    shopsLoaded: false,
    shopsLoading: false,
    currentSid: "",
    warehouses: [],
    whLoaded: false,
    whLoading: false,
    currentWhId: "",
  }),
  getters: {
    currentShop: (s) => s.shops.find((x) => String(x.sid) === String(s.currentSid)) || null,
    currentShopName: (s) => {
      const it = s.shops.find((x) => String(x.sid) === String(s.currentSid));
      return (it && (it.shop_name || it.name)) || "";
    },
    currentWarehouse: (s) =>
      s.warehouses.find((x) => String(x.id) === String(s.currentWhId)) || null,
    currentWhLabel: (s) => {
      const w = s.warehouses.find((x) => String(x.id) === String(s.currentWhId));
      return (w && (w.address || w.name)) || "";
    },
  },
  actions: {
    _readLocal() {
      try {
        this.currentSid = localStorage.getItem(SHOP_KEY) || "";
        this.currentWhId = localStorage.getItem(WH_KEY) || "";
      } catch (e) {}
    },
    async loadShops({ force = false } = {}) {
      if (this.shopsLoaded && !force) return;
      if (this.shopsLoading) return;
      this.shopsLoading = true;
      try {
        const data = await http.get("/api/user/shops");
        const raw = (data && (data.shops || data.items || [])) || [];
        this.shops = raw.map((x) => {
          const sid = x && (x.sid != null ? x.sid : x.seller_sid);
          return { ...x, sid: sid != null ? String(sid) : "" };
        });
        this.shopsLoaded = true;
        if (!this.currentSid) this._readLocal();
        if (!this.currentSid && this.shops.length) this.setShop(String(this.shops[0].sid));
      } catch (e) {
        this.shops = [];
      } finally {
        this.shopsLoading = false;
      }
    },
    async setShop(sid) {
      this.currentSid = String(sid || "");
      try {
        if (sid) localStorage.setItem(SHOP_KEY, String(sid));
        else localStorage.removeItem(SHOP_KEY);
      } catch (e) {}
      this.warehouses = [];
      this.whLoaded = false;
      if (sid) await this.loadWarehouses({ force: true });
      try {
        document.dispatchEvent(
          new CustomEvent("wb-global-shop-change", { detail: { seller_sid: this.currentSid } }),
        );
      } catch (e) {}
    },
    async loadWarehouses({ force = false } = {}) {
      if (!this.currentSid) return;
      if (this.whLoaded && !force) return;
      if (this.whLoading) return;
      this.whLoading = true;
      try {
        const data = await http.get("/api/user/shops/warehouses", {
          query: { seller_sid: this.currentSid },
        });
        this.warehouses = (data && (data.warehouses || data.items || [])) || [];
        this.whLoaded = true;
      } catch (e) {
        this.warehouses = [];
      } finally {
        this.whLoading = false;
      }
    },
    setWarehouse(id) {
      this.currentWhId = String(id || "");
      try {
        if (id) localStorage.setItem(WH_KEY, String(id));
        else localStorage.removeItem(WH_KEY);
      } catch (e) {}
      try {
        document.dispatchEvent(
          new CustomEvent("wb-global-warehouse-change", {
            detail: { warehouse_id: this.currentWhId },
          }),
        );
      } catch (e) {}
    },
  },
});
