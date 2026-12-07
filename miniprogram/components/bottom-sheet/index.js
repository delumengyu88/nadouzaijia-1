var OPEN_DELAY_MS = 280

Component({
  properties: {
    state: { type: String, value: 'default' },
    title: { type: String, value: '' },
    show: { type: Boolean, value: false },
    showHandle: { type: Boolean, value: true },
    keyboardHeight: { type: Number, value: 0 }
  },
  data: { entered: false },
  observers: {
    show: function (show) {
      var self = this
      if (this._timer) clearTimeout(this._timer)
      if (!show) {
        if (this.data.entered) this.setData({ entered: false })
        return
      }
      this._timer = setTimeout(function () {
        self.setData({ entered: true })
        self.triggerEvent('opened')
      }, OPEN_DELAY_MS)
    }
  },
  methods: {
    noop: function () {},
    close: function () { this.triggerEvent('close') }
  }
})
