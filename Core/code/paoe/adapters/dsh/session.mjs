import { randomUUID } from 'node:crypto'
import { isDeepStrictEqual } from 'node:util'

function originalFrame(phase, target, checkpoints, create) {
  const versions = phase.documents.map(doc => doc.kind === 'active_role'
    ? { kind: doc.kind, path: doc.path, version: doc.version, plan: doc.plan_version, approval: doc.roles_receipt }
    : { kind: doc.kind, path: doc.path, version: doc.version })
  const text = phase.documents.map(doc => '## ' + doc.kind + ' · ' + doc.path + '\n' + doc.body).join('\n\n')
  return create({
    source: { kind: 'paoe-context', form: 'instructions', home: target.home, versions, checkpoints },
    content: [{ type: 'text', text }],
  })
}

function sameFrame(message, frame) {
  return message?.role === 'user' && frame &&
    isDeepStrictEqual(message.source, frame.source) && isDeepStrictEqual(message.content, frame.content)
}

function turnFrame(documents, kind, target, create, { locator, authority } = {}) {
  const text = documents.map(doc => '## ' + doc.kind + ' · ' + doc.path +
    (doc.section ? '#' + doc.section : '') + '\n' + doc.body).join('\n\n')
  return create({
    source: { kind, form: 'instructions', home: target.home, ...(locator ? { locator } : {}) },
    content: [{ type: 'text', text: (authority ? '[PAOE 当前任务与动作]\n' + authority + '\n\n' : '') + text }],
  })
}

function latestFrame(history, frame) {
  return history.findLast(message => message.role === 'user' &&
    message.source?.kind === frame.source.kind && message.source.home === frame.source.home &&
    message.source.locator === frame.source.locator)
}

function hasInput(messages, original) {
  return messages.some(item => item.role === 'user' &&
    (item.id === original.id || (item.source?.kind === 'paoe-original-input' && item.source.originalId === original.id)) &&
    isDeepStrictEqual(item.content, original.content))
}

function nativeCompaction(ctx, agent) {
  const presets = ctx.get('agentPresets')
  const preset = presets?.composedPreset(agent.ctx)
  if (preset !== undefined) return { scope: preset, engine: presets.serviceFor(agent, 'compaction') }
  return { scope: 'host', engine: ctx.get('compaction') }
}

export function registerContextHooks(ctx, sessions, core, { createUserMessage, isAgentLoopRequest }) {
  const states = new Map()
  for (const target of Object.values(sessions)) {
    if (!target.project || !/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(target.home ?? '')) {
      throw new Error('Each selected DSH session needs its registered PAOE project and Home')
    }
  }
  ctx.effect(() => () => {
    for (const state of states.values()) state.recovery?.abort()
    states.clear()
  })

  function stateFor(agent) {
    const id = agent.session.id
    if (!Object.hasOwn(sessions, id)) return null
    let state = states.get(id)
    if (state?.agent !== agent) {
      state?.recovery?.abort()
      state = { agent, target: sessions[id], reason: 'resume', inputs: [], recoveries: 0, turn: 0, step: 0 }
      states.set(id, state)
    }
    return state
  }

  async function observe(s, action, detail = {}) {
    try {
      await core.observe(s.target, { session: s.agent.session.id, turn: s.turn, step: s.step, action,
        task: s.work?.task ?? '', ...detail })
    } catch (error) {
      ctx.logger.warn('PAOE could not record %s: %s', action, error.message)
    }
  }

  async function reload(s, reason, checkpoints, signal) {
    s.blocked = true
    let phase
    try {
      phase = await core.phase(s.target, reason, signal, { stable: true })
    } catch (error) {
      await observe(s, 'originals_unavailable', { reason, missing: error.missing ?? [] })
      throw error
    }
    s.frame = originalFrame(phase, s.target, checkpoints, createUserMessage)
    s.checkpoints = checkpoints
    s.framePending = true
    s.reason = undefined
    await observe(s, 'originals_read', { reason, task: '', versions: s.frame.source.versions })
  }

  async function prepareFrame(s, history, signal) {
    const last = history.findLast(message => message.role === 'user' &&
      message.source?.kind === 'paoe-context' && message.source.home === s.target.home)
    // The native checkpoint enters the request surface only when compaction
    // replaces history. A summary callback alone may precede that write.
    const checkpoints = history
      .filter(message => message.source?.kind === 'compact-checkpoint')
      .map(message => message.source.compactionId)
    if (!s.frame && last) {
      s.frame = last
      // Frames from 0.1.2 already in the visible history remain usable on resume.
      s.checkpoints = last.source.checkpoints ?? checkpoints
      s.reason = undefined
    }
    const compacted = checkpoints.some(id => !s.checkpoints?.includes(id))
    if (compacted || !s.frame) {
      await reload(s, compacted ? 'compact' : s.reason || 'resume', checkpoints, signal)
    }
    if (sameFrame(last, s.frame)) s.framePending = false
  }

  async function readTurn(s, signal, newTurn) {
    const phase = await core.phase(s.target, 'turn', signal)
    const current = phase.documents.find(doc => doc.kind === 'current')
    if (!current) throw new Error('PAOE did not return the current Home TODO')
    const guidance = phase.documents.filter(doc => doc.kind === 'work_guidance')
    const facts = phase.documents.filter(doc => doc.kind !== 'work_guidance')
    const shared = newTurn ? await core.sharedTurn(s.target, s.agent.session.id, 'dsh', signal) : undefined
    s.work = { full: s.frame, path: current.path, version: current.version, task: phase.task_id, shared, frames: [
      turnFrame(facts, 'paoe-turn', s.target, createUserMessage, {
        authority: [phase.authority, 'DSH 已自动登记本轮活跃，正常结束时自动登记休眠。请勿重复手动登记。',
          shared?.text].filter(Boolean).join('\n'),
      }),
      ...guidance.map(doc => turnFrame([doc], 'paoe-guidance', s.target, createUserMessage, {
        locator: doc.section ? doc.path + '#' + doc.section : doc.path,
      })),
    ] }
    await observe(s, 'turn_context_read', { task: phase.task_id })
  }

  ctx.on('agent/created', ({ agent, source }) => {
    const s = stateFor(agent)
    if (s) s.reason = source === 'clear' ? 'startup' : source
  })
  ctx.on('agent/disposed', ({ agent }) => {
    const s = states.get(agent.session.id)
    if (s?.agent === agent) {
      s.recovery?.abort()
      states.delete(agent.session.id)
    }
  })

  ctx.on('agent/pre-step', async ({ agent, messages, turn, step, signal }, next) => {
    const decision = await next()
    const s = stateFor(agent)
    if (!s || decision.kind !== 'enter' || (step === 1 && decision.messages.length === 0)) return decision
    signal.throwIfAborted()
    const newTurn = s.turn !== turn
    if (newTurn || !s.contact || s.reason) {
      s.contact = undefined
      s.contact = await core.contact(s.target, agent.session.id, signal)
    }
    s.turn = turn
    s.step = step
    s.muted = s.contact.stopped || await core.stopped(s.contact.stopFile)
    if (s.muted) {
      const automatic = m => ['paoe-continuation', 'paoe-recovery'].includes(m.source?.kind)
      if (messages.length && messages.every(automatic)) return { ...decision, messages: [] }
      return decision.messages.some(automatic)
        ? { ...decision, messages: decision.messages.filter(m => !automatic(m)) } : decision
    }
    // One registration per entered turn. Tool steps and compaction stay in it.
    if (newTurn) {
      // DSH turn numbers are local to a driver. Mint needs a distinct key after restart.
      s.turnId = undefined
      const turnId = randomUUID()
      await core.presence(s.target, agent.session.id, 'active', turnId)
      s.turnId = turnId
    }
    if (newTurn || s.reason || !s.compactionReady) {
      const { scope, engine } = nativeCompaction(ctx, agent)
      s.compactionReady = Boolean(engine)
      if (!engine) {
        s.blocked = true
        await observe(s, 'compaction_unavailable', { scope })
        throw new Error('DSH native compaction is unavailable in ' + scope + ' for ' + s.target.home)
      }
    }
    const direct = messages.filter(message => message.source?.kind === 'user')
    const fresh = direct.filter(message => !s.inputs.some(previous => previous.id === message.id))
    if (fresh.length) {
      s.inputs = newTurn ? direct : [...s.inputs, ...fresh]
      s.pending = undefined
      s.recovery?.abort()
      s.recoveries = 0
    }
    const history = [...agent.session.deriveMessages(), ...decision.messages]
    await prepareFrame(s, history, signal)
    if (newTurn || s.work?.full !== s.frame || await core.currentVersion(s.work.path) !== s.work.version) {
      s.blocked = true
      await readTurn(s, signal, newTurn)
    }
    signal.throwIfAborted()
    const additions = []
    if (s.framePending) additions.push(s.frame)
    for (const frame of s.work.frames) {
      if (!sameFrame(latestFrame(history, frame), frame)) additions.push(frame)
    }
    for (const input of s.inputs) {
      if (!hasInput(history, input)) {
        additions.push(createUserMessage({ source: { kind: 'paoe-original-input', form: 'instructions', originalId: input.id },
          content: input.content }))
      }
    }
    return additions.length ? { ...decision, messages: [...decision.messages, ...additions] } : decision
  })

  ctx.on('llm/stream', async function* (request, next) {
    if (!Object.hasOwn(sessions, request.sessionId ?? '')) { yield* next(); return }
    const s = states.get(request.sessionId)
    if (!s) throw new Error('PAOE has not restored the configured DSH session')
    if (!isAgentLoopRequest(request)) {
      if (request.purpose === 'compaction') {
        await observe(s, 'native_compaction_request')
      } else if (!request.purpose) {
        throw new Error('Unmarked DSH session request: check the AgentLoop SDK used by this installation')
      } else if (s.blocked) {
        throw new Error('Current PAOE task is blocked; read its originals or use native compaction')
      }
      yield* next()
      return
    }
    if (s.muted) { yield* next(); return }
    if (!s.frame || await core.stopped(s.contact.stopFile)) throw new Error('PAOE step is no longer active')
    // DSH deep-freezes this exact loop request before dispatch. Read it without rewriting it.
    const frame = request.messages.findLast(message => message.source?.kind === 'paoe-context' && message.source.home === s.target.home)
    const missing = s.inputs.filter(message => !hasInput(request.messages, message)).map(message => message.id)
    const checked = s.work
    const missingTurn = checked.frames.filter(part => !sameFrame(latestFrame(request.messages, part), part))
    if (!sameFrame(frame, s.frame) || missing.length || missingTurn.length) {
      s.blocked = true
      await observe(s, 'request_missing_originals', { checkpoint: 'DSH llm/stream', missingInputIds: missing,
        framePresent: sameFrame(frame, s.frame), missingTurn: missingTurn.map(part => part.source.kind) })
      throw new Error('DSH request lacks current PAOE originals for ' + s.target.home)
    }
    const model = await ctx.llm.resolveModelInfo(request.provider, request.model, request.signal)
    const window = model.context?.contextWindow
    const pressure = ctx.tokenMeter.measure(s.agent.session)
    const reserve = request.maxTokens ?? model.defaultMaxTokens ?? 0
    const available = window > 0 ? window - reserve : undefined
    const basis = { checkpoint: 'DSH llm/stream', frameId: frame.id, inputIds: s.inputs.map(m => m.id),
      versions: frame.source.versions, model: request.model, provider: request.provider,
      inputTokens: pressure.totalTokens, outputReserve: reserve, contextWindow: window ?? null }
    if (available !== undefined && pressure.totalTokens > available) {
      s.blocked = true
      const required = new Set([frame.id, ...s.work.frames.map(part => latestFrame(request.messages, part).id), ...s.inputs.map(m => m.id)])
      const visible = s.agent.session.deriveMessages()
      const selectedTokens = visible.length === pressure.nodes.length
        ? visible.reduce((sum, m, i) => required.has(m.id) || required.has(m.source?.originalId) ? sum + pressure.nodes[i].tokens : sum, 0)
        : undefined
      const task = s.recoveries === 0 && !(selectedTokens > available)
        ? await core.currentTask(s.target, request.signal) : ''
      const recoverable = Boolean(task)
      if (recoverable) {
        s.recoveries++
        s.pending = { task, turn: s.turn }
      }
      await observe(s, 'capacity_refused', { ...basis, task, selectedTokens, recovery: recoverable ? 'after_idle' : 'owner' })
      throw new Error('DSH request exceeds capacity for ' + s.target.home + '; external recovery: ' + (recoverable ? 'after idle' : 'owner'))
    }
    s.blocked = false
    await observe(s, 'request_checked', basis)
    // Do not acknowledge a newer frame if the session changed during model
    // or capacity checks for this one.
    if (checked.shared) {
      request.signal?.throwIfAborted()
      await checked.shared.confirm(request.signal)
      checked.shared = undefined
    }
    yield* next()
  })

  async function recover(s, pending, controller) {
    const { agent, target } = s, { signal } = controller
    if (agent.status !== 'idle' || s.turn !== pending.turn || signal.aborted) return
    const contact = await core.contact(target, agent.session.id, signal)
    if (contact.stopped || signal.aborted || await core.currentTask(target, signal) !== pending.task ||
        signal.aborted || agent.status !== 'idle' || s.turn !== pending.turn) return
    const { scope, engine } = nativeCompaction(ctx, agent)
    if (!engine) { await observe(s, 'compaction_unavailable', { scope }); return }
    const result = await engine.compactNow(agent, signal)
    if (!result) { await observe(s, 'no_compactable_history'); return }
    const prior = s.frame
    await prepareFrame(s, agent.session.deriveMessages(), signal)
    if (s.frame === prior || signal.aborted || await core.currentTask(target, signal) !== pending.task ||
        signal.aborted || agent.status !== 'idle' || s.turn !== pending.turn || await core.stopped(contact.stopFile)) return
    await observe(s, 'compaction_completed', { summarySeq: result.summarySeq, task: pending.task })
    agent.followup(createUserMessage({ source: { kind: 'paoe-recovery', form: 'instructions' },
      content: [{ type: 'text', text: '原生压缩已完成，沿当前工位原件接续 ' + pending.task + '。' }] }))
  }

  ctx.on('agent/status', ({ agent, status }) => {
    const s = states.get(agent.session.id)
    if (!s?.pending || s.agent !== agent || status !== 'idle') return
    const pending = s.pending
    s.pending = undefined
    const controller = new AbortController()
    s.recovery = controller
    // Maintenance needs idle. Schedule outside both the rejected request and the transition callback.
    setImmediate(() => recover(s, pending, controller).catch(async error => {
      if (!controller.signal.aborted) {
        ctx.logger.warn('PAOE compaction failed for %s: %s', s.target.home, error.message)
        await observe(s, 'compaction_failed', { reason: error.name })
      }
    }))
  })

  async function leaveRooms(s, turn, flag) {
    if (s.offlineTurn === turn) return
    s.offlineTurn = turn
    try {
      await core.stop(s.target, 'dsh:' + s.agent.session.id + ':' + turn,
        '', [flag])
    } catch (error) {
      if (s.offlineTurn === turn) s.offlineTurn = undefined
      throw error
    }
  }

  ctx.on('agent/turn-stopping', async ({ agent, turn, signal }) => {
    const s = states.get(agent.session.id)
    if (!s?.contact || s.agent !== agent) return
    if (signal.aborted || s.blocked || !s.frame || s.muted || await core.stopped(s.contact.stopFile)) {
      await leaveRooms(s, turn, signal.aborted ? '--interrupted' : '--presence-only')
      return
    }
    const flags = s.correctedTurn === turn ? ['--reentry'] : []
    const task = await core.currentTask(s.target, signal)
    const decision = await core.stop(s.target, 'dsh:' + agent.session.id + ':' + turn, task, flags, signal)
    if (decision.action === 'continue' && !flags.length && !signal.aborted && !await core.stopped(s.contact.stopFile)) {
      s.correctedTurn = turn
      agent.steer(createUserMessage({ source: { kind: 'paoe-continuation', form: 'instructions' },
        content: [{ type: 'text', text: decision.next_action }] }))
    }
  })

  ctx.on('session/event', async (session, event) => {
    const s = states.get(session.id)
    if (!s || s.agent.session !== session) return
    // The admitted session append, not pre-step, distinguishes a fresh user
    // message from injected context, a retry or a compaction checkpoint.
    if (event.type === 'user/message') {
      const message = event.data
      if (!s.contact || s.muted || message?.source?.kind !== 'user' || !message.id) return
      const id = message.id
      s.inputWrite = (s.inputWrite ?? Promise.resolve())
        .then(() => core.input(s.target, session.id, 'dsh', id))
        .catch(error => ctx.logger.warn('PAOE input for %s: %s', s.target.home, error.message))
      return s.inputWrite
    }
    if (event.type !== 'turn/end' || event.data.turn !== s.turn) return
    // turn-stopping can still steer another step. Only the final completed
    // event releases delayed mail. Capture the original turn ID before I/O.
    const turnId = s.turnId
    s.turnId = undefined
    const reason = event.data.reason?.kind
    const end = reason === 'completed' ? 'sleeping'
      : ['error', 'aborted', 'interrupted'].includes(reason) ? 'ended_error' : undefined
    if (end && turnId !== undefined && !s.muted && !s.blocked) {
      try {
        if (!await core.stopped(s.contact.stopFile) && states.get(session.id) === s && s.turn === event.data.turn) {
          await core.presence(s.target, session.id, end, turnId)
        }
      } catch (error) {
        ctx.logger.warn('PAOE end presence failed for %s turn %s turnId %s: %s',
          s.target.home, event.data.turn, turnId, error.message)
      }
    }
    if (['aborted', 'interrupted'].includes(reason)) {
      s.pending = undefined
      s.recovery?.abort()
      if (s.contact) {
        void leaveRooms(s, event.data.turn, '--interrupted')
          .catch(error => ctx.logger.warn('PAOE interrupt readback failed: %s', error.message))
      }
    }
  })
}
