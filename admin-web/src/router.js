import { createRouter, createWebHashHistory } from 'vue-router';
import { loadMe, session } from './api.js';
import Shell from './components/Shell.vue';

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  {
    path: '/',
    component: Shell,
    children: [
      { path: '', redirect: '/orders' },
      { path: 'orders', component: () => import('./views/Orders.vue'), meta: { title: '订单' } },
      { path: 'price', component: () => import('./views/Price.vue'), meta: { title: '价格配置' } },
      { path: 'users', component: () => import('./views/Users.vue'), meta: { title: '用户' } },
      { path: 'legacy/:page', component: () => import('./views/Legacy.vue'), meta: { title: '' } },
    ],
  },
  { path: '/:rest(.*)', redirect: '/orders' },
];

const router = createRouter({ history: createWebHashHistory(), routes });

router.beforeEach(async (to) => {
  if (!session.checked) await loadMe();
  if (to.meta.public) return session.me ? '/orders' : true;
  if (!session.me) return { path: '/login', query: { next: to.fullPath } };
  if (to.path === '/legacy/logs' && session.me.role !== 'admin') return '/orders';
  return true;
});

export default router;
