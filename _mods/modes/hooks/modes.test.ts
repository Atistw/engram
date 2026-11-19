import { test, expect } from 'claude-code/testing'

// 底層代表引擎：prompt.submit 原樣放行（帶回 context）；store、status、toast、open 吞掉
function engine($: any, on: any, store: Record<string, unknown> = {}, cfg?: string) {
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? 'D:\\Users\\Someone' : undefined }) as any)
  on('fs.read', (_$: any, e: any) => {
    if (e.path.replace(/\\/g, '/') === 'D:/Users/Someone/.claude/choice-mode.json' && cfg !== undefined) return { value: cfg }
    throw new Error('ENOENT')
  })
  on('prompt.submit', (_$: any, e: any) => ({ text: e.text, context: e.context }))
  on('store.get', (_$: any, e: any) => ({ value: store[e.key] }) as any)
  on('store.set', (_$: any, e: any) => {
    store[e.key] = e.value
    return { value: undefined } as any
  })
  on('ui.status', () => ({ value: undefined }) as any)
  on('ui.toast', () => ({ value: undefined }) as any)
  on('ui.open', () => ({ value: { isPlaced: true } }) as any)
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  return store
}

const ctx = (r: any): string => (r.context ?? []).join('\n')

test('預設沒開模式：不附任何 context（常駐規則 2026-10-24 移到 style_nudge.sh）', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const r: any = await $.prompt.submit({ text: '幫我看一下這個' })
  expect(ctx(r)).toBe('')
  expect(ctx(r)).not.toContain('modes 常駐')
})

test('切到選擇題：該輪被攔下，下一輪帶上規則', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const sw: any = await $.prompt.submit({ text: '溝通：選擇題' })
  expect(sw.drop).toContain('選擇題')
  const r: any = await $.prompt.submit({ text: '下一步怎麼走' })
  expect(ctx(r)).toContain('溝通模式：選擇題')
  expect(ctx(r)).toContain('A 固定是「回報原題」')
})

test('設定檔 show：選項顯示機率', async ($, on) => {
  engine($, on, {}, '{"probs":"show"}')
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.prompt.submit({ text: '溝通：選擇題' })
  const c = ctx(await $.prompt.submit({ text: '下一步' }))
  expect(c).toContain('約 N%')
  expect(c).toContain('其他（不選這幾個）')
})

test('設定檔 hidden：改成寫 HTML 註解', async ($, on) => {
  engine($, on, {}, '{"probs":"hidden"}')
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const c = ctx(await $.prompt.submit({ text: '溝通：選擇題\n下一步' }))
  expect(c).toContain('<!-- 猜你選')
  expect(c).not.toContain('約 N%')
})

test('設定檔 hide：hidden 的別名', async ($, on) => {
  engine($, on, {}, '{"probs":"hide"}')
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const c = ctx(await $.prompt.submit({ text: '溝通：選擇題\n下一步' }))
  expect(c).toContain('<!-- 猜你選')
  expect(c).not.toContain('約 N%')
})

test('設定檔 off：不提機率，其他規則照附', async ($, on) => {
  engine($, on, {}, '{"probs":"off"}')
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.prompt.submit({ text: '溝通：選擇題' })
  const c = ctx(await $.prompt.submit({ text: '下一步' }))
  expect(c).not.toContain('約 N%')
  expect(c).not.toContain('猜你選')
  expect(c).toContain('推薦排第一')
})

test('設定檔壞掉：退回 show', async ($, on) => {
  engine($, on, {}, '{壞掉')
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.prompt.submit({ text: '溝通：選擇題' })
  expect(ctx(await $.prompt.submit({ text: '下一步' }))).toContain('約 N%')
})

test('工作流可切換、可關閉，英文別名與冒號變體都認', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.prompt.submit({ text: 'work borrow' })
  expect(ctx(await $.prompt.submit({ text: '這個 repo 值不值得' }))).toContain('framework-adoption-gate')
  await $.prompt.submit({ text: '/工作：收尾交接' })
  const r: any = await $.prompt.submit({ text: '午休了' })
  expect(ctx(r)).toContain('收尾交接')
  for (const part of ['限制與偏好', '失敗或放棄', '未收尾', '下一步', '各附背景', '不隨庫同步的設定']) {
    expect(ctx(r)).toContain(part)
  }
  expect(ctx(r)).not.toContain('借鏡評估')
  await $.prompt.submit({ text: '工作：關' })
  expect(ctx(await $.prompt.submit({ text: '好' }))).not.toContain('工作流')
})

test('模式行後面接著請求：切換並把請求照常送出', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const r: any = await $.prompt.submit({ text: '工作:借鏡\n研究一下這個護照' })
  expect(r.drop).toBeUndefined()
  expect(r.text).toBe('研究一下這個護照')
  expect(ctx(r)).toContain('借鏡評估')
  const r2: any = await $.prompt.submit({ text: '溝通：選擇題\n工作：潤稿\n幫我潤這封' })
  expect(r2.text).toBe('幫我潤這封')
  expect(ctx(r2)).toContain('溝通模式：選擇題')
  expect(ctx(r2)).toContain('工作流：潤稿')
  expect(ctx(r2)).not.toContain('借鏡評估')
  const r3: any = await $.prompt.submit({ text: '好累\n工作：借鏡\n其他' })
  expect(r3.text).toBe('好累\n工作：借鏡\n其他')
})

test('不是模式名的句子照常送給模型，不被吞掉', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const r: any = await $.prompt.submit({ text: '工作 好累' })
  expect(r.drop).toBeUndefined()
  expect(r.text).toBe('工作 好累')
  const r2: any = await $.prompt.submit({ text: '工作：不存在的模式' })
  expect(r2.drop).toBeUndefined()
})

test('看不懂類的詞會附升級提醒，其他句子不會', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  expect(ctx(await $.prompt.submit({ text: '這段我看不懂，白話一點' }))).toContain('上一則他看不懂')
  expect(ctx(await $.prompt.submit({ text: '蛤？' }))).toContain('上一則他看不懂')
  expect(ctx(await $.prompt.submit({ text: '更新 TASKS' }))).not.toContain('上一則他看不懂')
  // 2026-11-10：貼上區塊後面自己打的字也算；貼上內容本身仍不算
  const P = '<pasted_content id="a">\n一段回覆\n</pasted_content id="a">'
  expect(ctx(await $.prompt.submit({ text: `這是另一個 session 的回覆\n${P}\n這段我看不懂` }))).toContain('上一則他看不懂')
  expect(ctx(await $.prompt.submit({ text: `這是另一個 session 的回覆\n<pasted_content id="b">\n看不懂\n</pasted_content id="b">` }))).not.toContain('上一則他看不懂')
})

test('溝通槽跨 session 記住，工作流不記', async ($, on) => {
  const store = engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.prompt.submit({ text: '溝通：先提案' })
  await $.prompt.submit({ text: '工作：潤稿' })
  expect(store.talk).toBe('先提案')
  expect(store.work).toBeUndefined()
})

test('模式窗格列出全部模式，按下去會切換', async ($, on) => {
  engine($, on)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const PANE = {
    plugin: 'modes',
    component: 'Pane',
    requestId: 'modes',
    props: { title: '模式', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 20 }, view: {} },
  } as const
  for (const surface of ['terminal', 'desktop', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    for (const name of ['選擇題', '先提案', '借鏡', '對上文件', '收尾交接', '潤稿']) {
      expect(await ui.find({ type: 'Button', text: new RegExp(name) })).toBeTruthy()
    }
    await ui.unmount()
  }
})

// 出錯記錄（2026-10-28）：hook 出錯要寫 ~/.claude/mod-errors/<mod>_<日期>.txt，並照原樣放行
function errorLog(on: any) {
  const files: Record<string, string> = {}
  const sl = (p: string) => p.split(String.fromCharCode(92)).join('/')
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? 'D:\\Users\\Someone' : undefined }) as any)
  on('fs.write', (_$: any, e: any) => {
    files[sl(e.path)] = e.text
    return { value: undefined } as any
  })
  return (mod: string) => {
    const hit = Object.entries(files).find(([p]) => p.startsWith(`D:/Users/Someone/.claude/mod-errors/${mod}_`))
    return hit ? hit[1].trim().split('\n') : []
  }
}

test('hook 出錯（窗格開不起來）：寫錯誤檔，prompt 照樣送出', async ($, on) => {
  const log = errorLog(on)
  on('prompt.submit', (_$: any, e: any) => ({ text: e.text, context: e.context }))
  on('store.get', () => ({ value: undefined }) as any)
  on('ui.status', () => ({ value: undefined }) as any)
  on('ui.open', () => {
    throw new Error('pane 壞了')
  })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const r: any = await $.prompt.submit({ text: '模式' })
  expect(r.drop).toBeUndefined()
  expect(r.text).toBe('模式')
  const [count, last] = log('modes')
  expect(count).toBe('1')
  expect(last).toContain('prompt.submit')
  expect(last).toContain('\tthrow\t')
})
