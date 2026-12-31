import { spawn } from 'node:child_process'
import { appendFile, mkdir, readFile, stat } from 'node:fs/promises'
import { basename, isAbsolute, join } from 'node:path'

// Invoke Python directly on Windows as well. All CLI parameters remain separate arguments.
export function childEnvironment(runtime) {
  const env = { ...process.env }
  delete env.CODEX_THREAD_ID
  delete env.CODEX_APP_TOOLS_PIPE_PATH
  if (runtime !== 'dsh') delete env.DSH_SESSION_ID
  if (runtime !== 'opencode') delete env.OPENCODE_SESSION_ID
  return env
}

function callPython(executable, args, signal, event, runtime) {
  signal?.throwIfAborted()
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, { env: childEnvironment(runtime), windowsHide: true, stdio: [event ? 'pipe' : 'ignore', 'pipe', 'pipe'], signal })
    if (event) {
      child.stdin.on('error', reject)
      child.stdin.end(JSON.stringify(event))
    }
    const out = [], err = []
    child.stdout.on('data', part => out.push(part))
    child.stderr.on('data', part => err.push(part))
    child.once('error', reject)
    child.once('close', code => {
      try {
        const text = Buffer.concat(code === 0 ? out : (err.length ? err : out)).toString('utf8')
        const result = JSON.parse(text)
        if (!result.ok || code !== 0) {
          const missing = result.missing ?? result.context?.missing ?? []
          const problem = new Error(result.error || missing.map(x => x.path + ' (' + x.reason + ')').join(', ') || 'PAOE CLI failed')
          problem.missing = missing.map(({ kind, path, reason }) => ({ kind, path, reason }))
          throw problem
        }
        resolve(result)
      } catch (error) {
        reject(error)
      }
    })
  })
}

export class PaosCore {
  constructor(config, runtime = 'dsh') {
    this.runtime = runtime
    if (!config.installation || !isAbsolute(config.installation)) throw new Error('PAOE installation descriptor required')
    this.config = config
  }

  async descriptor() {
    const data = JSON.parse((await readFile(this.config.installation, 'utf8')).replace(/^\uFEFF/, ''))
    if (data.schema !== 'paos-installation/v1' || !isAbsolute(data.source_root) || !isAbsolute(data.data_root)) {
      throw new Error('PAOE installation must identify its Source and Data roots')
    }
    return data
  }

  async run(script, args, signal, event) {
    const { source_root } = await this.descriptor()
    // Both DSH and OpenCode use the selected installation on every call.
    // Only a source checkout needs a Python from PATH.
    const plugin = join(source_root, '..', '..', '..')
    const python = this.config.python ?? (basename(plugin) === 'paoe-core'
      ? join(plugin, 'python', 'python.exe') : 'python')
    return callPython(python, [
      '-X', 'utf8', '-B', join(source_root, 'scripts', script), ...args,
    ], signal, event, this.runtime)
  }

  cli(args, signal) {
    return this.run('paos.py', ['--installation-file', this.config.installation, '--json', ...args], signal)
  }

  // The journal accepts identities only. Never forward a prompt, payload or token.
  input({ home, project }, session, runtime, input, signal) {
    return this.run('paos_activity.py', [this.config.installation], signal, { home, project, session, runtime, input })
  }

  async contact(target, sessionId, signal) {
    const row = await this.cli(['wake', 'status', target.project, target.home], signal)
    if (!row.configured || row.runtime !== 'dsh' || row.native_session_id !== sessionId) {
      throw new Error('PAOE Contact does not bind this DSH session to ' + target.home)
    }
    if (typeof row.stop_present !== 'boolean' || !row.stop_file) throw new Error('PAOE Contact has no verified STOP location')
    return { stopped: row.stop_present, stopFile: row.stop_file }
  }

  // Mint allocates the generation. Never substitute the host turn number.
  async presence(target, session, state, turnId, runtime = 'dsh', signal) {
    const args = ['mint', 'presence', target.home, '--runtime', runtime, '--session', session,
      '--state', state, '--turn-id', turnId]
    const row = await this.cli(args, signal)
    if (row.session !== session || row.state !== state || !Number.isInteger(row.generation)) {
      throw Object.assign(new Error('Invalid Mint presence receipt'), { code: 'protocol_error' })
    }
    return row.generation
  }

  async stopped(path) {
    try { await stat(path); return true }
    catch (error) { if (error.code === 'ENOENT') return false; throw error }
  }

  async phase(target, reason, signal, { stable = false } = {}) {
    const cat = this.config.catUrl ? ['--cat-url', this.config.catUrl] : []
    const value = await this.cli(['context', 'read', target.home, '--reason', reason,
      ...(stable ? ['--stable'] : []), ...cat], signal)
    if (value.schema !== 'paoe-context/v1' || value.home_id !== target.home || !value.documents?.length) {
      throw new Error('PAOE returned no verified originals for ' + target.home)
    }
    return value
  }

  async currentVersion(path) {
    const info = await stat(path, { bigint: true })
    return info.mtimeNs + ':' + info.size
  }

  async currentTask(target, signal) {
    const result = await this.cli(['context', 'current-task', target.home], signal)
    return result.task_id
  }

  // Do not put this delta in the cached context. Only acknowledge it after
  // the host has accepted the actual request, never on presence or a tool step.
  async sharedTurn(target, session, runtime, signal) {
    const args = ['mint', 'shared-turn', target.home, '--runtime', runtime, '--session', session]
    const { home, text, points } = await this.cli(args, signal)
    if (home !== target.home || typeof text !== 'string' || !Array.isArray(points)) {
      throw new Error('Unexpected Mint shared draft response for ' + target.home)
    }
    if (!text) return
    return {
      text,
      confirm: async current => {
        if (points.length) await this.cli([...args, ...points.flatMap(point => ['--shown', ...point])], current)
      },
    }
  }

  async rolesChanged(roles, target, signal) {
    for (const role of roles) {
      const room = role.path.slice('cat-role:'.length)
      const url = new URL('/api/rooms/' + encodeURIComponent(room) + '/team', this.config.catUrl)
      const response = await fetch(url, { signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(5000)]) : AbortSignal.timeout(5000) })
      if (!response.ok) throw new Error('Cannot read CAT role in ' + room + ' (HTTP ' + response.status + ')')
      const { team } = await response.json(), own = team.roles[target.home]
      if (team.accepted || !own?.approved || String(own.revision) !== role.version ||
          team.plan.version !== role.plan_version || team.roles_receipt !== role.roles_receipt) return true
      const latest = await this.cli(['team-plan', 'plan', team.plan.owner, '--task', team.plan.task], signal)
      if (latest.plan.version !== role.plan_version) return true
    }
    return false
  }

  stop(target, event, task, flags, signal) {
    const cat = this.config.catUrl ? ['--cat-url', this.config.catUrl] : []
    return this.cli(['context', 'stop', target.home, '--event', event, ...(task ? ['--task', task] : []), ...flags, ...cat], signal)
  }

  async observe(target, record) {
    const { data_root } = await this.descriptor()
    const dir = join(data_root, 'runtime', 'dsh-context', target.home)
    await mkdir(dir, { recursive: true })
    await appendFile(join(dir, 'events.jsonl'), JSON.stringify({ at: new Date().toISOString(), ...record }) + '\n', 'utf8')
  }
}
