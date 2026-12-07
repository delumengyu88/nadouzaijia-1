Component({
  properties: {
    state: { type: String, value: 'default' },
    label: { type: String, value: '' },
    value: { type: String, value: '' },
    placeholder: { type: String, value: '请输入联系手机号' },
    layout: { type: String, value: '' },
    helper: { type: String, value: '' },
    showHelper: { type: Boolean, value: false },
    maxlength: { type: Number, value: 11 }
  },
  methods: {
    onInput: function (e) { this.triggerEvent('input', { value: e.detail.value }) },
    onFocus: function () { this.triggerEvent('focus') },
    onEdit: function () { this.triggerEvent('edit') }
  }
})
