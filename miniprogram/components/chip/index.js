Component({
  properties: {
    state: { type: String, value: 'default' },
    label: { type: String, value: '全部' },
    count: { type: String, value: '' },
    showCount: { type: Boolean, value: false }
  },
  methods: { onTap: function () { if (this.data.state !== 'disabled') this.triggerEvent('tap') } }
})
