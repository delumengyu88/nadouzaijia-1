<template>
  <div class="wrap">
    <div class="box">
      <div class="brand"><span class="mark">那</span>那豆在架 · 后台</div>
      <t-form :data="f" label-align="top" @submit="login">
        <t-form-item label="账号"><t-input v-model="f.username" autocomplete="username" placeholder="员工账号" /></t-form-item>
        <t-form-item label="密码"><t-input v-model="f.password" type="password" autocomplete="current-password" placeholder="密码" @enter="login" /></t-form-item>
        <t-alert v-if="err" theme="error" :message="err" class="err" />
        <t-button block theme="primary" type="submit" :loading="loading">登录</t-button>
      </t-form>
    </div>
  </div>
</template>
<script setup>
import { reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { call, session } from '../api.js';

const f = reactive({ username: '', password: '' });
const err = ref('');
const loading = ref(false);
const router = useRouter();
const route = useRoute();
async function login() {
  err.value = '';
  loading.value = true;
  try {
    const r = await call('/api/v1/admin/auth/login', { method: 'POST', json: f, allow401: true });
    session.me = { username: r.username, role: r.role };
    router.replace(route.query.next || '/orders');
  } catch (e) { err.value = e.message; } finally { loading.value = false; }
}
</script>
<style scoped>
.wrap { min-height: 100vh; display: flex; align-items: center; justify-content: center; background: var(--td-bg-color-page); }
.box { width: 360px; background: var(--td-bg-color-container); border-radius: 8px; padding: 32px; box-shadow: 0 4px 16px rgba(0,0,0,.06); }
.brand { font-size: 18px; font-weight: 600; display: flex; gap: 8px; align-items: center; margin-bottom: 24px; }
.mark { width: 28px; height: 28px; border-radius: 6px; background: #7af5fe; display: inline-flex; align-items: center; justify-content: center; }
.err { margin-bottom: 16px; }
</style>
