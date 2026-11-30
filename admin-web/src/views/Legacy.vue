<template>
  <div class="page">
    <div class="page-head"><h1>{{ info.title }}</h1><t-tag variant="outline">旧版页面</t-tag></div>
    <div class="card">
      <p>{{ info.desc }}</p>
      <p class="muted">这一页还没改版，暂时在旧版后台里操作，账号和权限通用。改版排在第二批。</p>
      <t-button theme="primary" @click="open">在旧版后台中打开</t-button>
    </div>
  </div>
</template>
<script setup>
import { computed } from 'vue';
import { useRoute } from 'vue-router';

const PAGES = {
  data: { title: '数据入库', desc: '查看每天的入库批次、待分类平台和待核验任务，上传片名矩阵和维权片单。' },
  info: { title: '数据说明', desc: '数据来源、入库规则、去重和计费口径的说明。' },
  support: { title: '客服设置', desc: '小程序客服页的按钮、企业微信二维码、工作时间和常见问题。' },
  logs: { title: '日志', desc: '后台所有操作的记录。' },
};
const route = useRoute();
const info = computed(() => PAGES[route.params.page] || PAGES.data);
const open = () => window.open('/admin/v3/', '_blank');
</script>
