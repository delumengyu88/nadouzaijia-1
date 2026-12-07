Component({
  properties: {
    state: { type: String, value: 'default' },
    label: { type: String, value: '全部' },
    count: { type: String, value: '' },
    showCount: { type: Boolean, value: false },
    filled: { type: Boolean, value: false },
    icon: { type: String, value: '' }
  },
  methods: { onTap: function () { if (this.data.state !== 'disabled') this.triggerEvent('tap') } }
})
