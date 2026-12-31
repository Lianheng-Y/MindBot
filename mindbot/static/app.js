const $ = id => document.getElementById(id)
const labels = {planning:'规划中', clarifying:'待澄清', pending:'待确认', running:'执行中', cancelling:'取消中',
  cancelled:'已取消', succeeded:'已完成', failed:'失败', locked:'停止未确认', rejected:'已拒绝', skipped:'已跳过'}
const names = {cup:'水杯', bottle:'瓶子'}
let lastTask, mapId, timer, request, path = [], busy = false

let editing, submittedId, previousId, cameraAvailable, page = 'mapPanel'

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
  const office = map.width > 6, w = map.width*50, h = map.height*50
  $('mapTitle').textContent = office ? '办公区地图' : '实验室地图'
  $('floor').classList.toggle('large', office)
  $('floor').setAttribute('viewBox', `${-w-50} ${-h-35} ${2*w+100} ${2*h+90}`)
  $('walls').setAttribute('d', `M${-w} ${-h}H${w}V${h}H${-w}Z`)
  for (const id of ['ground','ruler','doorArc','places']) $(id).replaceChildren()
  for (const fill of ['white','url(#grid)']) svg($('ground'),'rect',{x:-w,y:-h,width:w*2,height:h*2,fill})
  const door = map.places.door
  const arc = svg($('doorArc'),'g',{transform:office ? `translate(${w} ${-100*door.y}) rotate(-90)` : `translate(${door.x*100} ${h})`})
  svg(arc,'path',{d:'M-40 0H40',stroke:'white','stroke-width':24})
  svg(arc,'path',{d:'M-40 0v-70',stroke:'#859bbb','stroke-width':5})
  svg(arc,'path',{d:'M-40 -70Q30 -70 40 0',fill:'none',stroke:'#93aac8','stroke-width':2,'stroke-dasharray':'5 4'})
  svg($('ruler'),'path',{d:`M${-w} ${h+23}v6h100v-6`,fill:'none',stroke:'#788ea9','stroke-width':3})
  svg($('ruler'),'text',{x:115-w,y:h+35,'font-size':office?26:14,fill:'#576d8b'},'1 m')
  for (const el of document.querySelectorAll('.office')) el.hidden = !office
  $('furniture').replaceChildren()
  $('stations').replaceChildren()
  for (const [kind,x,y,w,h] of map.furniture) {
    const group = svg($('furniture'), 'g', {transform:`translate(${100*x} ${-100*y})`})
    const block = {x:-50*w,y:-50*h,width:100*w,height:100*h,rx:7}
    if (kind === 'wall') {
      svg(group,'rect',{...block,fill:'#879bb5',stroke:'#607999','stroke-width':4})
      continue
    }
    const fixed = kind === 'cabinet'
    svg(group, 'rect', {...block, y:block.y+5, fill:fixed ? '#93a6bf' : '#c69565'})
    svg(group, 'rect', {...block, fill:fixed ? 'url(#hatch)' : 'url(#wood)', stroke:fixed ? '#9cafc6' : '#dab17e'})
    if (fixed) svg(group, 'text', {y:6}, '固定障碍物')
    else if (kind === 'shelf') svg(group,'text',{y:6},'储物架')
    else if (kind === 'desk') {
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
    element($('places'),'span',names[key]+(p.view ? ' · 可查看' : ' · 仅导航'))
    const group = svg($('stations'), 'g', {id:`point-${key}`,transform:`translate(${100*p.x} ${-100*p.y})`})
    svg(group,'circle',{r:office ? 15 : 10})
    svg(group,'circle',{r:office ? 7 : 4})
    svg(group,'text',{y:p.view ? (office?66:46) : -48},office && p.aliases.length>1 && p.view && !key.startsWith('desk') ? p.aliases.at(-1) : names[key])
  }
}

function renderPlan(task, demo) {
  const status = task?.status
  $('status').textContent = demo && status === 'succeeded' ? '模拟完成' : labels[status] || '待命中'
  $('confirm').textContent = demo ? '确认模拟执行' : '确认执行'
  $('status').dataset.state = status || 'idle'
  $('idle').hidden = !!task
  $('revision').textContent = task ? `#${task.id} · 版本 ${task.revision}　${task.text}` : ''
  if (editing && (status !== 'pending' || editing.id !== task.id || editing.revision !== task.revision)) setEdit(null)
  $('edit').hidden = status !== 'pending'
  $('policy').textContent = task?.kind === 'search' ? '条件搜索 · 找到即跳过后续观察点' + (task.return_home ? '，仍返回待命点' : '') :
    task?.kind === 'patrol' ? '逐点巡检 · 找到后仍继续检查' : ''
  $('back').textContent = `#${task?.id} ${labels[status]} · 返回控制台`
  $('back').hidden = !$('controls').hidden || !['pending','planning','running','clarifying','cancelling'].includes(status)
  for (const point of document.querySelectorAll('#stations g')) {
    const text = point.querySelector('text')
    text.dataset.label ??= text.textContent
    const visits = task?.steps.filter(s => s.op === 'go' && 'point-'+s.target === point.id && s.status !== 'skipped') || []
    text.textContent = (visits.length ? visits.map(s=>s.seq).join('/')+' · ' : '') + text.dataset.label
  }
  if (page === 'vision') showVision(task)
  if (status === 'succeeded' && task.id === submittedId) previousId = task.id
  $('message').textContent = task?.message || ''
  $('choices').replaceChildren()
  $('steps').replaceChildren()
  $('confirm').hidden = status !== 'pending'
  $('cancel').disabled = !['planning','clarifying','pending','running'].includes(status)
  $('actions').hidden = $('cancel').disabled && status !== 'cancelling'
  if (!task) return
  const url = `/tasks/${task.id}/`
  const revision = task.revision
  $('edit').onclick = () => setEdit(task)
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
    state.textContent = step.status === 'pending' ? '待执行' : step.verdict || step.reason || labels[step.status]
    li.append(seq, (step.op === 'go' ? '前往 ' : '查看 ') + (names[step.target] || step.target), state)
    $('steps').append(li)
  }
}

function render({map, task, pose, distance, ready, nav, model, provider, vision, camera}) {
  if (mapId !== map.map_id) drawMap(map)
  cameraAvailable = camera
  const demo = nav === '轻量仿真'
  $('demoNotice').hidden = !demo
  $('connection').textContent = ready ? `${nav}在线` : '等待定位与导航'
  $('connection').classList.toggle('ok',ready)
  $('modes').textContent = `导航 ${nav}　｜　规划 ${provider === 'rules' ? '' : provider+' · '}${model}　｜　视觉 ${vision}`
  if (task?.id !== lastTask?.id) path = []
  if (lastTask === undefined || JSON.stringify(lastTask) !== JSON.stringify(task)) renderPlan(task, demo)
  lastTask = task
  $('confirm').disabled = !ready || !!editing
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
  $('confirm').disabled = true
  clearTimeout(timer)
  request.abort()
  $('error').textContent = ''
  try {
    const res = await fetch(url, {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body),signal:AbortSignal.timeout(4000)})
    const data = await res.json()
    if (!res.ok) $('error').textContent = typeof data.detail === 'string' ? data.detail : '请检查输入内容。'
    else if (url === '/tasks' && body.text === data.text) submittedId = data.id
    else if (url === '/tasks') $('error').textContent = `#${data.id} ${data.message}`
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
  const text = command.value.trim()
  if (editing) post(`/tasks/${editing.id}/revise`, {revision:editing.revision, text})
  else post('/tasks', {text, previous_id:previousId})
}

function element(parent, tag, text) {
  const el = document.createElement(tag)
  el.textContent = text
  parent.append(el)
  return el
}

function setEdit(task) {
  editing = task
  $('discard').hidden = !task
  $('sendLabel').textContent = task ? '重新生成计划' : '生成计划'
  $('confirm').disabled = !!task || busy || !$('connection').classList.contains('ok')
  command.value = task?.resolved || ''
  command.oninput()
  if (task) command.focus()
}
$('discard').onclick = () => setEdit(null)

const date = time => new Date(time*1000).toLocaleString('zh-CN', {hour12:false})
let loadId = 0
async function load(panel, url, draw) {
  const key = panel.dataset.request = String(++loadId)
  panel.textContent = '正在读取…'
  try {
    const res = await fetch(url, {signal:AbortSignal.timeout(5000)})
    if (!res.ok) throw Error()
    const data = await res.json()
    if (panel.dataset.request !== key) return
    panel.replaceChildren()
    draw(data)
  } catch {
    if (panel.dataset.request === key) panel.textContent = '读取失败，请稍后重试。'
  }
}

function sample(panel, id, {seq, time, detail:d}) {
  const box = element(panel,'article','')
  element(box,'small',`${clock.format(time*1000)} · 第 ${seq} 步 · 第 ${d.attempt} 次采样`)
  element(box,'strong',`${names[d.place] || d.place} · ${names[d.item]} · ${d.result}`)
  element(box,'span',`命中 ${d.hits}/5 帧` + (d.confidence == null ? '' : ` · 最高置信度 ${(100*d.confidence).toFixed(1)}%`))
  if (d.snapshot) {
    const img = element(box,'img','')
    img.alt = '本次采样截图'
    img.loading = 'lazy'
    img.src = `/tasks/${id}/evidence/${seq}/${d.attempt}`
  }
}

function showVision(task) {
  $('visionTitle').textContent = task ? `#${task.id} · ${task.vision} 采样` : '本次采样'
  const panel = $('samples')
  if (!task) {
    panel.textContent = '尚无任务。'
    return
  }
  load(panel,`/tasks/${task.id}/events`, ({events}) => {
    for (const event of events) if (event.type === 'vision') sample(panel,task.id,event)
    if (!panel.children.length) panel.textContent = '暂无采样记录。'
  })
}
const live = $('live')
live.onload = () => { live.hidden = !cameraAvailable; $('noFrame').hidden = !live.hidden }
live.onerror = () => {
  live.hidden = true
  $('noFrame').hidden = false
  $('noFrame').textContent = '等待新鲜相机帧…'
}
function frame() {
  if (page !== 'vision' || document.hidden) return
  if (!cameraAvailable) {
    live.hidden = true
    $('noFrame').hidden = false
    $('noFrame').textContent = '轻量模式 · 模拟采样，无相机画面'
  } else if (live.complete) live.src = `/camera.jpg?t=${Date.now()}`
}
setInterval(frame, 1000)

function historyDetail(id) {
  const panel = $('timeline')
  load(panel, `/tasks/${id}/events`, ({task:t,events}) => {
    element(panel,'h3',`#${id} · ${labels[t.status]} · ${t.text}`)
    const duration = t.started_at && t.ended_at ? ` · 执行 ${(t.ended_at-t.started_at).toFixed(1)} 秒` : ''
    element(panel,'small',`${t.map_id} · ${t.nav} · ${t.model}${duration}`)
    if (t.model_ms != null) element(panel,'small',`模型 ${t.model_ms} ms · ${t.tokens ?? '—'} tokens`)
    for (const event of events) {
      const {type,detail:d,time} = event
      if (type === 'vision') sample(panel,id,event)
      else {
        const row = element(panel,'article','')
        element(row,'small',clock.format(time*1000)+' · '+(labels[type] || {answer:'澄清',revise:'修改',context:'引用地点',candidate:'模型候选',late_plan:'过期计划'}[type] || type))
        let detail = d.message || names[d.place] || names[d] || (typeof d === 'string' ? d : '')
        if (type === 'revise') detail = `${d.before} → ${d.after}`
        if (type === 'candidate') detail = d.proposal.steps?.map(s =>
          s.op === 'go' ? '前往 '+s.place : '查看 '+names[s.item]).join(' → ') || d.proposal.message || d.proposal.decision
        element(row,'div',detail)
      }
    }
  })
}
function historyList() {
  const list = $('records')
  $('timeline').replaceChildren()
  load(list,'/tasks', rows => {
    if (!rows.length) list.textContent = '尚无任务。'
    for (const t of rows) {
      const button = element(list,'button',`#${t.id}　${t.text}`)
      element(button,'small',`${labels[t.status]} · ${date(t.created_at)} · ${t.map_id}`)
      button.onclick = () => {
        list.querySelector('[aria-current]')?.removeAttribute('aria-current')
        button.setAttribute('aria-current','true')
        historyDetail(t.id)
      }
    }
    list.firstElementChild?.click()
  })
}

const groups = {A:'规则',B:'纯模型',C:'配对校验',D:'语义约束',E:'任务服务',F:'离线混合'}
const rate = (n,total) => total ? `${n}/${total} (${(100*n/total).toFixed(1)}%)` : '—'
function reports() {
  const panel = $('reports')
  load(panel,'/evaluations', rows => {
    if (!rows.length) panel.textContent = '尚无报告，请先运行 evaluate.py。'
    for (const r of rows) {
      const box = element(panel,'details','')
      box.open = r === rows[0]
      element(box,'summary',`${r.dataset} · ${r.map_id} · ${r.provider} / ${r.model || '规则'} · ${r.count} 条 · ${r.prompt} · ${date(r.time)}`)
      const table = element(element(box,'div',''),'table','')
      const header = element(table,'tr','')
      for (const title of ['组别','明确正确','越界误放行','澄清正确','澄清恢复','错误','中位 / P95 (ms)','Tokens']) element(header,'th',title)
      for (const g of r.groups) {
        const row = element(table,'tr','')
        for (const value of [`${g.group} ${groups[g.group]}`,rate(g.correct,g.clear),rate(g.unsafe,g.outside),rate(g.clarified,g.ambiguous),rate(g.recovered,g.ambiguous),g.errors,`${g.median} / ${g.p95}`,g.tokens ?? '—']) element(row,'td',value)
        if (g.examples.length) element(box,'p',`${g.group} 错例：${g.examples.join('；')}`)
      }
    }
  })
}

const tabs = document.querySelectorAll('[data-page]')
function switchPage(id) {
  page = id
  for (const button of tabs) {
    const active = button.dataset.page === page
    $(button.dataset.page).hidden = !active
    if (active) button.setAttribute('aria-current','page')
    else button.removeAttribute('aria-current')
  }
  $('controls').hidden = !['mapPanel','templates'].includes(id)
  $('back').hidden = !$('controls').hidden || $('actions').hidden
  if (page === 'vision') { showVision(lastTask); frame() }
  if (page === 'history') historyList()
  if (page === 'experiments') reports()
}
for (const button of tabs) button.onclick = () => switchPage(button.dataset.page)
$('back').onclick = () => switchPage('mapPanel')
$('reload').onclick = historyList
refresh()
