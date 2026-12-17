import { createRouter, createWebHashHistory } from 'vue-router';
import { loadMe, session } from './api.js';
import Shell from './components/Shell.vue';

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  {
    path: '/',
    component: Shell,
    children: [
      { path: '', redirect: '/home' },
      { path: 'home', component: () => import('./views/Home.vue'), meta: { title: '工作台' } },
      { path: 'orders', component: () => import('./views/Orders.vue'), meta: { title: '订单' } },
      { path: 'users', component: () => import('./views/Users.vue'), meta: { title: '用户' } },
      { path: 'listings', component: () => import('./views/Listings.vue'), meta: { title: '在架查询' } },
      { path: 'data', component: () => import('./views/Data.vue'), meta: { title: '数据入库' } },
      { path: 'platform-requests', component: () => import('./views/PlatformRequests.vue'), meta: { title: '平台需求' } },
      { path: 'gifts', component: () => import('./views/Gifts.vue'), meta: { title: '红包管理' } },
      { path: 'invite', component: () => import('./views/Invite.vue'), meta: { title: '邀请奖励' } },
      { path: 'price', component: () => import('./views/Price.vue'), meta: { title: '价格配置' } },
      { path: 'support', component: () => import('./views/Support.vue'), meta: { title: '客服设置' } },
      { path: 'announcements', component: () => import('./views/Announcements.vue'), meta: { title: '公告管理' } },
      { path: 'agreements', component: () => import('./views/Agreements.vue'), meta: { title: '协议管理' } },
      { path: 'info', component: () => import('./views/Info.vue'), meta: { title: '数据说明' } },
      { path: 'staff', component: () => import('./views/Staff.vue'), meta: { title: '员工账号', admin: true } },
      { path: 'logs', component: () => import('./views/Logs.vue'), meta: { title: '操作日志', admin: true } },
      // Old bookmarks from batch 1 land on the new pages.
      { path: 'legacy/:page', redirect: (to) => '/' + ({ data: 'data', info: 'info', support: 'support', logs: 'logs' }[to.params.page] || 'home') },
    ],
  },
  { path: '/:rest(.*)', redirect: '/home' },
];

const router = createRouter({ history: createWebHashHistory(), routes });

router.beforeEach(async (to) => {
  if (!session.checked) await loadMe();
  if (to.meta.public) return session.me ? '/home' : true;
  if (!session.me) return { path: '/login', query: { next: to.fullPath } };
  if (to.meta.admin && session.me.role !== 'admin') return '/home';
  return true;
});

export default router;
