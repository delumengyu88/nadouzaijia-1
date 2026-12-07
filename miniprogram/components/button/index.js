Component({
  options: { virtualHost: true },
  properties: {
    type: { type: String, value: 'primary' },
    state: { type: String, value: 'default' },
    size: { type: String, value: 'large' },
    label: { type: String, value: '按钮' },
    loadingLabel: { type: String, value: '处理中' },
    showIcon: { type: Boolean, value: false },
    icon: { type: String, value: 'check' },
    openType: { type: String, value: '' },
    buttonId: { type: String, value: '' },
    fill: { type: Boolean, value: false },
    soft: { type: Boolean, value: false },
    // 按内容宽度显示（盖掉原生 button 的默认宽度），用于卡片里和底栏里的小按钮
    fit: { type: Boolean, value: false }
  },
  methods: {
    onTap: function () {
      if (this.data.state === 'disabled' || this.data.state === 'loading') return
      this.triggerEvent('tap')
    },
    onAgree: function (e) { this.triggerEvent('agreeprivacyauthorization', e.detail || {}) }
  }
})
