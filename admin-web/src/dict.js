// One dictionary for every code value the backend returns. Nothing raw reaches the screen.
export const KIND = { all: '全部', evidence: '委托取证', source: '获取来源', unlock: '解锁', recharge: '灵石 / 会员' };
export const CHANNEL = { beans: '扣灵石', member: '会员次数', jsapi: '微信支付', xpay: '虚拟支付' };
export const ROLE = { admin: '管理员', support: '客服' };
export const STATUS = {
  unpaid: '待支付', paid: '已支付', pending: '待处理', accepted: '处理中',
  done: '已完成', refunding: '退款中', refunded: '已退款', closed: '已关闭',
};
// theme + variant per status: every status a tab can show gets its own look.
export const STATUS_LOOK = {
  pending: { theme: 'warning', variant: 'light' },
  accepted: { theme: 'primary', variant: 'light' },
  done: { theme: 'success', variant: 'light' },
  refunding: { theme: 'danger', variant: 'light' },
  refunded: { theme: 'default', variant: 'light' },
  paid: { theme: 'success', variant: 'light' },
  unpaid: { theme: 'warning', variant: 'outline' },
  closed: { theme: 'default', variant: 'outline' },
};
// Statuses that actually occur per order kind (unpaid/closed source and evidence are hidden).
export const KIND_STATUSES = {
  evidence: ['pending', 'accepted', 'done', 'refunding', 'refunded'],
  source: ['pending', 'accepted', 'done', 'refunding', 'refunded'],
  unlock: ['paid'],
  recharge: ['unpaid', 'paid', 'closed'],
};
export const KIND_CHANNELS = {
  evidence: ['jsapi', 'beans', 'xpay'],
  source: ['jsapi', 'beans'],
  unlock: ['beans', 'member'],
  recharge: ['jsapi', 'xpay'],
};
export const LEDGER = {
  recharge: '充值', unlock: '解锁', source: '获取来源', evidence: '委托取证',
  adjust: '人工调整', refund: '退灵石退款', legacy: '旧版迁移',
  gift: '收到红包', gift_send: '送出红包', gift_back: '红包退回',
};
export const ACTION = {
  accept: '接单', deliverable: '保存网盘链接', upload_pdf: '上传 PDF', complete: '完成交付',
  not_retrieved: '取证失败并退款', full_refund: '取证失败全额退款',
  source_refund: '获取来源退款', source_refund_delivered: '获取来源已交付后退款',
  recharge_refund: '退充值灵石', member_refund: '退会员',
  refund_sync: '查询退款结果', note: '修改内部备注',
  reveal_contact: '查看完整手机号', close: '关闭订单（已先在微信侧关单）', close_found_paid: '关单前发现已支付，按支付成功入账',
  auto_refund: '超时自动退款',
};
export const PLATFORM_TYPES = ['有线', 'IPTV', 'OTT', 'APP', '小程序'];
export const UNLOCK_SCOPE = [
  { value: 'search', label: '仅当次搜索有效' },
  { value: 'permanent', label: '永久有效' },
  { value: 'pass', label: '按通行证' },
  { value: 'free', label: '免费' },
];
export const SOURCE_MODE = [
  { value: 'beans', label: '扣灵石' },
  { value: 'rmb', label: '人民币' },
];
export const RECHARGE_CHANNELS = [
  { value: 'jsapi', label: '微信支付' },
  { value: 'xpay', label: '虚拟支付' },
];
export const EVIDENCE_CHANNELS = [
  { value: 'beans', label: '扣灵石' },
  { value: 'jsapi', label: '微信支付' },
  { value: 'xpay', label: '虚拟支付' },
];
export const optionLabel = (opts, v) => (opts.find((o) => o.value === v) || {}).label || '未设置';
