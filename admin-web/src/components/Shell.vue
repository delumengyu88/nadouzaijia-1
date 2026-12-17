<template>
  <t-layout class="shell">
    <t-aside width="232px" class="aside">
      <div class="logo"><span class="mark">刀</span>飞刀帮 · 后台</div>
      <t-menu :value="active" theme="dark" @change="go">
        <t-menu-item v-for="m in menus" :key="m.path" :value="m.path">
          <template #icon><component :is="m.icon" /></template>
          {{ m.label }}
        </t-menu-item>
      </t-menu>
    </t-aside>
    <t-layout class="main">
      <t-header class="header">
        <span class="crumb">{{ title }}</span>
        <t-dropdown :options="userMenu" trigger="click" @click="onUser">
          <t-button variant="text">
            <template #icon><user-circle-icon /></template>
            {{ me.username }} · {{ ROLE[me.role] || '员工' }}
            <template #suffix><chevron-down-icon /></template>
          </t-button>
        </t-dropdown>
      </t-header>
      <t-content class="content"><router-view /></t-content>
    </t-layout>
    <password-dialog v-model:visible="pwd" />
  </t-layout>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { MessagePlugin } from 'tdesign-vue-next';
import {
  OrderIcon, MoneyIcon, UserIcon, UploadIcon, BookIcon, ServiceIcon, HistoryIcon,
  UserCircleIcon, ChevronDownIcon, HomeIcon, SearchIcon, UsergroupIcon, GiftIcon, NotificationIcon, ShareIcon, FileIcon,
  ChartIcon,
} from 'tdesign-icons-vue-next';
import { call, session } from '../api.js';
import { ROLE } from '../dict.js';
import PasswordDialog from './PasswordDialog.vue';

const route = useRoute();
const router = useRouter();
const me = computed(() => session.me || {});
const pwd = ref(false);

const ALL = [
  { path: '/home', label: '工作台', icon: HomeIcon },
  { path: '/orders', label: '订单', icon: OrderIcon },
  { path: '/users', label: '用户', icon: UserIcon },
  { path: '/listings', label: '在架查询', icon: SearchIcon },
  { path: '/data', label: '数据入库', icon: UploadIcon },
  { path: '/platform-requests', label: '平台需求', icon: ChartIcon },
  { path: '/gifts', label: '红包管理', icon: GiftIcon },
  { path: '/invite', label: '邀请奖励', icon: ShareIcon },
  { path: '/price', label: '价格配置', icon: MoneyIcon },
  { path: '/support', label: '客服设置', icon: ServiceIcon },
  { path: '/announcements', label: '公告管理', icon: NotificationIcon },
  { path: '/agreements', label: '协议管理', icon: FileIcon },
  { path: '/info', label: '数据说明', icon: BookIcon },
  { path: '/staff', label: '员工账号', icon: UsergroupIcon, admin: true },
  { path: '/logs', label: '操作日志', icon: HistoryIcon, admin: true },
];
const menus = computed(() => ALL.filter((m) => !m.admin || me.value.role === 'admin'));
const active = computed(() => (menus.value.find((m) => route.path.startsWith(m.path)) || {}).path);
const title = computed(() => (ALL.find((m) => route.path.startsWith(m.path)) || {}).label || '');
const go = (p) => router.push(p);

const userMenu = [
  { content: '修改密码', value: 'password' },
  { content: '退出登录', value: 'logout' },
];
async function onUser(item) {
  if (item.value === 'password') { pwd.value = true; return; }
  try { await call('/api/v1/admin/auth/logout', { method: 'POST' }); } catch { /* already out */ }
  session.me = null;
  MessagePlugin.success('已退出登录');
  router.replace('/login');
}
</script>

<style scoped>
.shell { height: 100vh; }
.aside { background: #0b0e13; height: 100vh; position: sticky; top: 0; }
.aside :deep(.t-default-menu) { width: 100% !important; background: transparent; }
.logo { color: #fff; font-size: 16px; font-weight: 600; padding: 20px 20px 16px; display: flex; align-items: center; gap: 8px; white-space: nowrap; }
.mark { width: 26px; height: 26px; border-radius: 6px; background: #7af5fe; color: #0b0e13; display: inline-flex; align-items: center; justify-content: center; font-size: 14px; }
.main { min-width: 0; height: 100vh; overflow: auto; }
.header { display: flex; align-items: center; justify-content: space-between; background: var(--td-bg-color-container); padding: 0 16px 0 24px; height: 56px; border-bottom: 1px solid var(--td-component-stroke); position: sticky; top: 0; z-index: 130; }
.crumb { font-weight: 600; }
.content { min-width: 0; }
</style>
