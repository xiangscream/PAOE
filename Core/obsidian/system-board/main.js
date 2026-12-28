// Obsidian only supplies its API to the plugin entry file. Load the adapter
// from the active vault, so two windows never share an installation.
const obsidian = require('obsidian')
const path = require('path')
const id = 'system-board'

module.exports = class SystemBoard extends obsidian.Plugin {
  onload() {
    const dir = path.join(this.app.vault.adapter.getBasePath(), this.manifest.dir)
    const SystemView = require(path.join(dir, 'host/obsidian.js'))(obsidian, require('electron').shell)
    this.registerView(id, leaf => new SystemView(leaf))
    const show = async target => {
      const ws = this.app.workspace
      let leaf = ws.getLeavesOfType(id)[0]
      if (!leaf) {
        leaf = ws.getLeaf('tab')
        await leaf.setViewState({ type: id, active: true })
      }
      await ws.revealLeaf(leaf)
      ws.setActiveLeaf(leaf, { focus: true })
      if (target) leaf.view.focusTarget(target)
    }
    this.registerObsidianProtocolHandler(id, params => show(params.focus))
    this.addCommand({ id: 'open-system-board', name: '打开 System 画板', callback: () => show() })
    this.addRibbonIcon('workflow', 'System 画板', () => show())
  }
}
