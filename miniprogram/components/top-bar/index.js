Component({
  properties: {
    tone: { type: String, value: 'success' },
    message: { type: String, value: '' },
    action: { type: String, value: '查看' },
    showAction: { type: Boolean, value: true }
  },
  methods: {
    onAction: function () { this.triggerEvent('action') },
    onClose: function () { this.triggerEvent('close') }
  }
})
