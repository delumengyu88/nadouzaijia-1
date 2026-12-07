Component({
  properties: {
    show: { type: Boolean, value: false },
    title: { type: String, value: '' },
    icon: { type: String, value: 'star' },
    name: { type: String, value: '' },
    sub: { type: String, value: '' },
    rows: { type: Array, value: [] },
    note: { type: String, value: '' },
    total: { type: String, value: '' },
    paying: { type: Boolean, value: false }
  },
  methods: {
    close: function () { this.triggerEvent('close') },
    confirm: function () { if (!this.data.paying) this.triggerEvent('confirm') },
    doc: function (e) { this.triggerEvent('doc', { id: e.currentTarget.dataset.id }) },
    noop: function () {}
  }
})
