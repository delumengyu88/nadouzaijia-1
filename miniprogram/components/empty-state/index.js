Component({
  properties: {
    type: { type: String, value: 'empty' },
    title: { type: String, value: '还没有内容' },
    caption: { type: String, value: '' },
    action: { type: String, value: '' }
  },
  methods: { onTap: function () { this.triggerEvent('action') } }
})
