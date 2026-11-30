// Same staff session cookie as the old workbench. Every error is shown in Chinese.
import { reactive } from 'vue';

export const V3 = '/api/v1/admin/v3';
export const session = reactive({ me: null, checked: false });

const KNOWN = {
  'admin only': '当前账号没有权限做这项操作',
  'authentication required': '登录已过期，请重新登录',
  'invalid credentials': '账号或密码不正确',
  'account locked': '尝试次数过多，请 30 分钟后再试或联系管理员',
  'account disabled': '账号已停用，请联系管理员',
  'ban reason is required': '请填写封禁原因',
  'ban reason is too long': '封禁原因太长',
  'temporary ban requires an end time': '临时封禁需要选择结束时间',
  'ban end time must be in the future': '结束时间必须晚于现在',
  'user is not banned': '这个用户没有被封禁',
  'username already exists': '这个账号已经存在',
};

export function explain(status, data) {
  const raw = (data && (data.message || data.detail)) || '';
  if (typeof raw === 'string' && KNOWN[raw]) return KNOWN[raw];
  if (status === 401) return '账号或密码不正确，或登录已过期';
  if (status === 403) return '当前账号没有权限做这项操作';
  if (status === 404) return '没有找到对应记录';
  if (status === 423) return '尝试次数过多，请 30 分钟后再试或联系管理员';
  if (typeof raw === 'string' && /[\u4e00-\u9fa5]/.test(raw)) return raw;
  if (status >= 500) return '服务器暂时出错，请稍后再试';
  return '操作没有完成，请检查填写内容';
}

export class ApiError extends Error {
  constructor(status, data) {
    super(explain(status, data));
    this.status = status;
    this.data = data;
  }
}

export async function call(path, opt = {}) {
  const url = path.startsWith('/api/') ? path : V3 + path;
  const headers = { ...(opt.headers || {}) };
  let body = opt.body;
  if (opt.json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(opt.json);
  }
  const res = await fetch(url, { method: opt.method || 'GET', credentials: 'same-origin', headers, body });
  const type = res.headers.get('content-type') || '';
  const data = type.includes('json') ? await res.json().catch(() => null) : await res.text();
  if (res.status === 401 && !opt.allow401) {
    session.me = null;
    if (!location.hash.startsWith('#/login')) location.hash = '#/login';
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}

export const qs = (obj) => {
  const q = new URLSearchParams();
  Object.entries(obj).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') q.set(k, v);
  });
  return q.toString();
};

export async function loadMe() {
  try {
    session.me = await call('/api/v1/admin/auth/me', { allow401: true });
  } catch {
    session.me = null;
  }
  session.checked = true;
  return session.me;
}

export const isAdmin = () => session.me && session.me.role === 'admin';
