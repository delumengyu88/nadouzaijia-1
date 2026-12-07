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
  data: { pic: '' },
  observers: {
    image: function (image) {
      var pic = typeof image === 'string' ? image : ''
      if (pic !== this.data.pic) this.setData({ pic: pic })
    }
  },
  methods: {
    onTap: function () {
      if (this.data.state === 'disabled' || this.data.state === 'loading') return
      if (this.data.state === 'paywall') { this.triggerEvent('paywall'); return }
      this.triggerEvent('tap')
    }
  }
})
