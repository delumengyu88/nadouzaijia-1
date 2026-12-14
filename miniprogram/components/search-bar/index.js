Component({
  properties: {
    state: { type: String, value: 'default' },
    value: { type: String, value: '' },
    placeholder: { type: String, value: '输入节目名' },
    helper: { type: String, value: '' },
    showHelper: { type: Boolean, value: false },
    action: { type: String, value: '免费查' },
    readonly: { type: Boolean, value: false }
  },
  methods: {
    onInput: function (e) { this.triggerEvent('input', { value: e.detail.value }) },
    onFocus: function () { this.triggerEvent('focus') },
    onBox: function () { if (this.data.readonly) this.triggerEvent('focus') },
    onField: function () {
      if (this.data.state === 'disabled' || !this.data.readonly) return
      this.triggerEvent('focus')
    },
    onGo: function () {
      if (this.data.state === 'disabled') return
      if (this.data.readonly) {
        this.triggerEvent('focus')
        return
      }
      this.triggerEvent('confirm')
    },
    onConfirm: function () { this.onGo() }
  }
})
