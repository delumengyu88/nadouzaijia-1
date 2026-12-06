Component({
  properties: {
    state: { type: String, value: 'default' },
    value: { type: String, value: '' },
    placeholder: { type: String, value: '输入节目名' },
    helper: { type: String, value: '' },
    showHelper: { type: Boolean, value: false },
    action: { type: String, value: '免费查' }
  },
  methods: {
    onInput: function (e) { this.triggerEvent('input', { value: e.detail.value }) },
    onFocus: function () { this.triggerEvent('focus') },
    onConfirm: function () { if (this.data.state !== 'disabled') this.triggerEvent('confirm') }
  }
})
