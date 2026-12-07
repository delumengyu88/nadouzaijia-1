Component({
  properties: {
    state: { type: String, value: 'default' },
    title: { type: String, value: '' },
    show: { type: Boolean, value: false },
    tone: { type: String, value: 'default' },
    image: { type: String, value: '' }
  },
  methods: { noop: function () {}, close: function () { this.triggerEvent('close') } }
})
