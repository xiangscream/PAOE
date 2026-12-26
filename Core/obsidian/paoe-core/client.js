const f = require('node:fs')
const path = require('node:path')
const { spawn } = require('node:child_process')

// Separate argv entries keep spaces, quotes and non-ASCII paths intact.
// Stdin carries user content. A failed call is reported once, never resent.
function invoke(python, script, args, installation, input = '') {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-B', '-X', 'utf8', script, ...args], {
      windowsHide: true,
      env: { ...process.env, PAOS_INSTALLATION_FILE: installation },
    })
    let output = '',
      errors = ''
    child.stdout.setEncoding('utf8').on('data', (text) => {
      output += text
    })
    child.stderr.setEncoding('utf8').on('data', (text) => {
      errors += text
    })
    child.on('error', reject)
    child.stdin.on('error', reject)
    child.stdin.end(input)
    child.on('close', (code) => {
      if (code !== 0) {
        let reason = errors.trim().split('\n').at(-1) || output.trim()
        try {
          reason = JSON.parse(output || errors).error || reason
        } catch (e) {
          if (!(e instanceof SyntaxError)) return reject(e)
        }
        return reject(Error(reason || 'PAOE 无法执行这次操作'))
      }
      try {
        resolve(JSON.parse(output))
      } catch (e) {
        reject(Error('本地程序未能返回结果 · ' + e.message))
      }
    })
  })
}

module.exports = function client(vault, dir, installation) {
  const source = path.join(dir, 'Core', 'code', 'paoe')
  const python = path.join(dir, 'python', 'python.exe')
  const plugins = path.dirname(dir)
  const script = (name) => path.join(source, 'scripts', name + '.py')
  const cli = (args, input) =>
    invoke(
      python,
      script('paos'),
      ['--installation-file', installation, '--json', ...args],
      installation,
      input,
    )
  const worker = (key, action) =>
    invoke(
      python,
      script('paos_plugin_worker'),
      [key, action, '--installation-file', installation],
      installation,
    )
  const current = () => {
    if (!f.existsSync(installation)) return null
    const cfg = JSON.parse(f.readFileSync(installation, 'utf8').replace(/^\uFEFF/, ''))
    return cfg.system_root &&
      path.relative(cfg.system_root, vault) === '' &&
      path.relative(cfg.source_root, source) === ''
      ? cfg
      : null
  }
  const prepareAgy = (who, session) =>
    invoke(
      python,
      path.join(dir, 'Project-Template', 'Workstations', '_workstation', 'notices', 'antigravity.py'),
      ['--installation-file', installation, '--home', who, '--session-id', session],
      installation,
    )
  return { vault, plugins, dir, python, installation, source, cli, worker, current, prepareAgy }
}
