<template>
  <t-dialog :visible="visible" header="修改密码" :confirm-btn="{ content: '保存新密码', loading }" @confirm="save" @close="close" @cancel="close">
    <t-form label-align="top" :data="f">
      <t-form-item label="原密码"><t-input v-model="f.old" type="password" autocomplete="current-password" /></t-form-item>
      <t-form-item label="新密码" help="12 到 128 个字符"><t-input v-model="f.next" type="password" autocomplete="new-password" /></t-form-item>
      <t-form-item label="再输一次新密码"><t-input v-model="f.again" type="password" autocomplete="new-password" /></t-form-item>
    </t-form>
  </t-dialog>
</template>
<script setup>
import { reactive, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call } from '../api.js';

defineProps({ visible: Boolean });
const emit = defineEmits(['update:visible']);
const f = reactive({ old: '', next: '', again: '' });
const loading = ref(false);
const close = () => { Object.assign(f, { old: '', next: '', again: '' }); emit('update:visible', false); };
async function save() {
  if (f.next.length < 12) return MessagePlugin.warning('新密码至少 12 个字符');
  if (f.next !== f.again) return MessagePlugin.warning('两次输入的新密码不一致');
  loading.value = true;
  try {
    await call('/me/password', { method: 'POST', json: { old_password: f.old, new_password: f.next } });
    MessagePlugin.success('密码已修改，下次登录请用新密码');
    close();
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
</script>
