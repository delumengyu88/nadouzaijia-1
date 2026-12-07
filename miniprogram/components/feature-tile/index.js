Component({
  properties: {
    size: { type: String, value: 'small' },
    state: { type: String, value: 'default' },
    tone: { type: String, value: 'tile' },
    fluid: { type: Boolean, value: false },
    title: { type: String, value: '获取来源' },
    caption: { type: String, value: '' },
    icon: { type: String, value: 'file' },
    image: { type: String, value: '' }
  },
  methods: { onTap: function () { if (this.data.state !== 'disabled') this.triggerEvent('tap') } }
})
