Component({
  properties: { theme: { type: String, value: 'light' } },
  methods: {
    back: function () { this.triggerEvent('back') },
    home: function () { this.triggerEvent('home') }
  }
})
