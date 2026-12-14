// 键盘高度会在动画和拼音候选栏期间连发。先合并一小段，再忽略过小的变化。
var DEBOUNCE_MS = 64
var THRESHOLD_PX = 56
var GAP_PX = 56

function round(height) {
  var n = Math.round(Number(height) || 0)
  return n > 0 ? n : 0
}

// current 是上次已经采用的高度。samples 是这一小段里收到的高度。
// 收起（最后一次是 0）必须落下；从 0 弹起用这段里的最大高度，把候选栏算进去。
// 已经抬起之后，变化小于阈值就不动，避免候选栏出现和收起把弹层顶来顶去。
function settle(current, samples) {
  current = round(current)
  var list = samples || []
  if (!list.length) return current
  var last = round(list[list.length - 1])
  if (!last) return 0
  var next = 0
  for (var i = 0; i < list.length; i++) {
    var height = round(list[i])
    if (height > next) next = height
  }
  if (!current || next === current) return next
  if (Math.abs(next - current) < THRESHOLD_PX) return current
  return next
}

// 在键盘顶部再留一截，输入框不会贴到键盘或被候选栏挡住。
function lift(height) {
  height = round(height)
  return height ? height + GAP_PX : 0
}

module.exports = {
  DEBOUNCE_MS: DEBOUNCE_MS,
  THRESHOLD_PX: THRESHOLD_PX,
  GAP_PX: GAP_PX,
  settle: settle,
  lift: lift
}
