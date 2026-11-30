<template>
  <t-dialog :visible="visible" header="上传交付物" width="560px" :confirm-btn="{ content: '保存交付物', loading: saving }" @confirm="save" @close="close" @cancel="close">
    <p class="muted">交付物两项都要有：网盘分享链接加提取码，以及一份 PDF。用户在小程序「我的」里查看。</p>
    <t-form label-align="top">
      <t-form-item label="网盘分享链接">
        <div class="row"><t-input v-model="link" placeholder="粘贴网盘分享链接" /><t-input v-model="code" placeholder="提取码" style="width: 110px" /></div>
      </t-form-item>
      <t-form-item label="PDF 文件">
        <div>
          <t-button variant="outline" @click="pick">{{ file || pdfName ? '换一个 PDF' : '选择 PDF' }}</t-button>
          <span class="fname">{{ file ? file.name : pdfName || '还没有 PDF' }}</span>
          <input ref="input" type="file" accept="application/pdf" style="display: none" @change="onPick" />
        </div>
      </t-form-item>
    </t-form>
  </t-dialog>
</template>
<script setup>
import { ref, watch } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call } from '../api.js';

// Uses the same deliverable endpoints as the old page; nothing about upload handling changes here.
const props = defineProps({ visible: Boolean, orderNo: String });
const emit = defineEmits(['update:visible', 'saved']);
const link = ref('');
const code = ref('');
const pdfName = ref('');
const file = ref(null);
const saving = ref(false);
const input = ref(null);

watch(() => [props.visible, props.orderNo], async () => {
  if (!props.visible || !props.orderNo) return;
  file.value = null;
  try {
    const o = await call('/orders/' + props.orderNo);
    const d = o.deliverable || {};
    link.value = d.link || ''; code.value = d.code || ''; pdfName.value = d.pdf_name || '';
  } catch (e) { MessagePlugin.error(e.message); }
});
const pick = () => input.value.click();
function onPick(ev) {
  const f = ev.target.files[0];
  ev.target.value = '';
  if (!f) return;
  if (f.type !== 'application/pdf' && !/\.pdf$/i.test(f.name)) return MessagePlugin.warning('请选择 PDF 文件');
  file.value = f;
}
const close = () => emit('update:visible', false);
async function save() {
  if (!/^https?:\/\//.test(link.value.trim())) return MessagePlugin.warning('请填写以 http 开头的分享链接');
  if (!code.value.trim()) return MessagePlugin.warning('请填写提取码');
  saving.value = true;
  try {
    await call(`/orders/${props.orderNo}/deliverable`, { method: 'PUT', json: { link: link.value.trim(), code: code.value.trim() } });
    if (file.value) {
      await call(`/orders/${props.orderNo}/pdf`, { method: 'PUT', body: file.value, headers: { 'Content-Type': 'application/pdf', 'X-Filename': encodeURIComponent(file.value.name) } });
    }
    MessagePlugin.success('交付物已保存');
    close();
    emit('saved');
  } catch (e) { MessagePlugin.error(e.message); } finally { saving.value = false; }
}
</script>
<style scoped>
.row { display: flex; gap: 8px; width: 100%; }
.fname { margin-left: 12px; color: var(--td-text-color-secondary); }
</style>
