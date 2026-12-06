var nav = require('../../utils/nav')
Component({
  properties: {
    type: { type: String, value: 'secondary' },
    title: { type: String, value: '' }
  },
  data: { pad: 96, top: 48, height: 32 },
  lifetimes: {
    attached: function () {
      var box = nav.layout()
      this.setData({ pad: box.capsulePad, top: box.capsuleTop, height: box.capsuleHeight })
    }
  },
  methods: {
    onBack: function () { this.triggerEvent('back') },
    onHome: function () { this.triggerEvent('home') }
  }
})
