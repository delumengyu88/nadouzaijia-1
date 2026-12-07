Component({
  properties: {
    type: { type: String, value: 'nav' },
    state: { type: String, value: 'default' },
    title: { type: String, value: '' },
    value: { type: String, value: '' },
    unit: { type: String, value: '' },
    showValue: { type: Boolean, value: false },
    meta: { type: String, value: '' },
    platform: { type: String, value: '' },
    date: { type: String, value: '' },
    image: { type: String, value: '' }
  },
  methods: {
    onTap: function () {
      if (this.data.state === 'disabled' || this.data.state === 'loading') return
      if (this.data.state === 'paywall') { this.triggerEvent('paywall'); return }
      this.triggerEvent('tap')
    }
  }
})
