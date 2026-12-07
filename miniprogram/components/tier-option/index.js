Component({
  properties: {
    state: { type: String, value: 'default' },
    name: { type: String, value: '48 小时内交付' },
    tag: { type: String, value: '' },
    price: { type: String, value: '¥999' },
    caption: { type: String, value: '' },
    tone: { type: String, value: 'brand' },
    mark: { type: String, value: '' },
    layout: { type: String, value: '' },
    chip: { type: Boolean, value: false }
  },
  methods: {
    onTap: function () {
      if (this.data.state === 'disabled' && !this.data.chip) return
      this.triggerEvent('tap')
    }
  }
})
