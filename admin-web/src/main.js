import { createApp } from 'vue';
import TDesign from 'tdesign-vue-next';
import 'tdesign-vue-next/es/style/index.css';
import App from './App.vue';
import CellText from './components/CellText.vue';
import router from './router.js';
import './theme.css';

createApp(App).use(router).use(TDesign).component('CellText', CellText).mount('#app');
