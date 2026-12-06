Component({
  properties: {
    kicker: { type: String, value: '' },
    title: { type: String, value: '公告' },
    body: { type: String, value: '' },
    link: { type: String, value: '' },
    showLink: { type: Boolean, value: false },
    showIllustration: { type: Boolean, value: false },
    button: { type: String, value: '知道了' },
    image: { type: String, value: '' }
  },
  methods: {
    onButton: function () { this.triggerEvent('confirm') },
    onLink: function () { this.triggerEvent('link') }
  }
})
