import { createApp } from "vue";
import { createPinia } from "pinia";
import App from "./App.vue";
import router from "./router";
import "./styles/index.css";

const app = createApp(App);
app.use(createPinia());
app.use(router);
app.mount("#app");

// 给 body/html 打上 SPA 作用域 class，使 tokens.css 生效
document.documentElement.classList.add("wb-spa");
document.body.classList.add("wb-spa");
