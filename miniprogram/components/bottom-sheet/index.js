Component({
  properties: {
    state: { type: String, value: 'default' },
    title: { type: String, value: '' },
    show: { type: Boolean, value: false },
    showHandle: { type: Boolean, value: true }
  },
  methods: { noop: function () {}, close: function () { this.triggerEvent('close') } }
})
