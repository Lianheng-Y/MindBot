const $ = id => document.getElementById(id)
const labels = {planning:'规划中', clarifying:'待澄清', pending:'待确认', running:'执行中', cancelling:'取消中',
  cancelled:'已取消', succeeded:'已完成', failed:'失败', locked:'停止未确认', rejected:'已拒绝', skipped:'已跳过'}
const names = {cup:'水杯', bottle:'瓶子'}
let lastTask, mapId, timer, request, path = [], busy = false

function svg(parent, tag, attrs, text = '') {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag)
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value)
  el.textContent = text
  parent.append(el)
  return el
}

function drawMap(map) {
  mapId = map.map_id
  $('mapName').textContent = `${mapId}  ·  ${map.width} × ${map.height} m`
  $('furniture').replaceChildren()
  $('stations').replaceChildren()
  for (const [x,y,w,h] of map.blocks) {
    const group = svg($('furniture'), 'g', {transform:`translate(${100*x} ${-100*y})`})
    const block = {x:-50*w,y:-50*h,width:100*w,height:100*h,rx:7}
    svg(group, 'rect', {...block, y:block.y+5, fill:y < 0 ? '#93a6bf' : '#c69565'})
    svg(group, 'rect', {...block, fill:y < 0 ? 'url(#hatch)' : 'url(#wood)', stroke:y < 0 ? '#9cafc6' : '#dab17e'})
    if (y < 0) svg(group, 'text', {y:6}, '固定障碍物')
    else if (x < 2) {
      svg(group, 'use', {href:'#screen'})
      svg(group, 'use', {href:'#plant', x:x < 0 ? -54 : 54, y:-5})
    } else {
      svg(group, 'use', {href:'#plant'})
      svg(group, 'use', {href:'#papers', transform:'translate(-42 0) rotate(-9)'})
      svg(group, 'use', {href:'#papers', transform:'translate(42 0) rotate(9)'})
    }
  }
  for (const [key,p] of Object.entries(map.places)) {
    names[key] = p.aliases[0]
    const group = svg($('stations'), 'g', {id:`point-${key}`,transform:`translate(${100*p.x} ${-100*p.y})`})
    svg(group,'circle',{r:10})
    svg(group,'circle',{r:4})
    svg(group,'text',{y:p.view ? 46 : -46},names[key])
  }
}

function renderPlan(task, demo) {
  const status = task?.status
  $('status').textContent = demo && status === 'succeeded' ? '模拟完成' : labels[status] || '待命中'
  $('confirm').textContent = demo ? '确认模拟执行' : '确认执行'
  $('status').dataset.state = status || 'idle'
  $('idle').hidden = !!task
  $('revision').textContent = task ? `#${task.id} · 版本 ${task.revision}　${task.text}` : ''
  $('message').textContent = task?.message || ''
  $('choices').replaceChildren()
  $('steps').replaceChildren()
  $('confirm').hidden = status !== 'pending'
  $('cancel').disabled = !['planning','clarifying','pending','running'].includes(status)
  $('actions').hidden = $('cancel').disabled && status !== 'cancelling'
  if (!task) return
  const url = `/tasks/${task.id}/`
  const revision = task.revision
  $('confirm').onclick = () => post(url+'confirm', {revision})
  $('cancel').onclick = () => post(url+'cancel', {})
  if (status === 'clarifying') for (const choice of task.choices) {
    const button = document.createElement('button')
    button.textContent = names[choice]
    button.onclick = () => post(url+'answer', {revision,choice})
    $('choices').append(button)
  }
  for (const step of task.steps) {
    const li = document.createElement('li')
    li.className = step.status
    const seq = document.createElement('span'), state = document.createElement('small')
    seq.textContent = step.seq
    state.textContent = step.status === 'pending' ? '待执行' : labels[step.status]
    li.append(seq, (step.op === 'go' ? '前往 ' : '查看 ') + names[step.target], state)
    $('steps').append(li)
  }
}

function render({map, task, pose, distance, ready, nav, model, vision}) {
  if (mapId !== map.map_id) drawMap(map)
  const demo = nav === '轻量仿真'
  $('demoNotice').hidden = !demo
  $('connection').textContent = ready ? `${nav}在线` : '等待定位与导航'
  $('connection').classList.toggle('ok',ready)
  $('modes').textContent = `导航 ${nav}　｜　规划 ${model}　｜　视觉 ${vision}`
  if (task?.id !== lastTask?.id) path = []
  if (lastTask === undefined || JSON.stringify(lastTask) !== JSON.stringify(task)) renderPlan(task, demo)
  lastTask = task
  $('confirm').disabled = !ready
  const current = task?.steps.find(s => s.status === 'running')
  const target = current?.op === 'inspect' ? task.steps[current.seq-2].target : current?.target
  for (const key of Object.keys(map.places)) $('point-'+key).classList.toggle('active',key === target)
  $('target').textContent = names[target] || '—'
  $('distance').textContent = ready && distance != null ? distance.toFixed(2)+' m' : '—'
  $('marker').setAttribute('visibility',pose && ready ? 'visible' : 'hidden')
  $('position').textContent = '—'
  if (pose && ready) {
    const [x,y,yaw] = pose
    const near = Object.values(map.places).find(p => Math.hypot(p.x-x,p.y-y)<.2)
    $('position').textContent = near?.aliases[0] || `${x.toFixed(1)}, ${y.toFixed(1)} m`
    const point = `${Math.round(x*100)},${Math.round(-y*100)}`
    $('marker').setAttribute('transform',`translate(${point})`)
    $('heading').setAttribute('transform',`rotate(${-yaw*180/Math.PI})`)
    if ((task?.status === 'running' || task?.status === 'cancelling') && path.at(-1) !== point) path.push(point)
  }
  $('trail').setAttribute('points',path.join(' '))
}

async function refresh() {
  request = new AbortController()
  try {
    const res = await fetch('/lab',{signal:AbortSignal.any([request.signal, AbortSignal.timeout(3000)])})
    if (!res.ok) throw Error()
    render(await res.json())
  } catch (err) {
    if (err.name === 'AbortError') return
    $('connection').textContent = '连接中断'
    $('connection').classList.remove('ok')
    $('confirm').disabled = true
  }
  timer = setTimeout(refresh, lastTask?.status === 'running' ? 250 : 800)
}

async function post(url, body) {
  if (busy) return
  busy = true
  clearTimeout(timer)
  request.abort()
  $('error').textContent = ''
  try {
    const res = await fetch(url, {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body),signal:AbortSignal.timeout(4000)})
    const data = await res.json()
    if (!res.ok) $('error').textContent = typeof data.detail === 'string' ? data.detail : '请检查输入内容。'
    else if (url === '/tasks' && body.text !== data.text) $('error').textContent = `#${data.id} ${data.message}`
  } catch {
    $('error').textContent = '请求未得到响应，请核对当前任务状态。'
  } finally {
    busy = false
    refresh()
  }
}

const clock = new Intl.DateTimeFormat('zh-CN', {timeStyle:'medium', hour12:false})
function updateClock() { $('time').textContent = clock.format(new Date()) }
updateClock()
setInterval(updateClock, 1000)

if (document.fullscreenEnabled) {
  const expand = $('expand')
  expand.hidden = false
  expand.onclick = () => document.fullscreenElement ? document.exitFullscreen() : $('mapPanel').requestFullscreen()
  document.onfullscreenchange = () => {
    const full = !!document.fullscreenElement
    expand.title = full ? '退出全屏' : '全屏查看地图'
    expand.setAttribute('aria-label', expand.title)
    expand.querySelector('use').setAttribute('href', full ? '#shrinkIcon' : '#expandIcon')
  }
}

const command = $('command')
command.oninput = () => { $('counter').textContent = `${command.value.length} / 200` }
for (const button of document.querySelectorAll('[data-text]')) button.onclick = () => {
  command.value = button.dataset.text
  command.oninput()
  command.focus()
}
command.form.onsubmit = event => {
  event.preventDefault()
  post('/tasks', {text:command.value.trim()})
}
refresh()
