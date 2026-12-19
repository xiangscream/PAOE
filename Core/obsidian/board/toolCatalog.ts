import MarkdownIt from 'tool-markdown'
import type {LibraryItem} from 'ui/types'

export type Reference = LibraryItem & {toolId?: string, content?: string, original?: ()=>Promise<string>}
const parser = MarkdownIt({html:false})
const names: Record<string,string> = {
  'paoe-cli':'PAOE CLI', 'paos-cli':'PAOE CLI', 'obsidian-cli':'Obsidian CLI',
  'github-cli':'GitHub CLI', 'lark-cli':'飞书 CLI', 'git':'Git', 'node':'Node.js',
  'python':'Python', 'ffmpeg':'FFmpeg', 'opencode':'OpenCode', 'antigravity':'Antigravity'
}

// Use the registered Markdown table as the source of truth. Table tokens preserve
// escaped pipes inside command arguments. No command in the document is executed.
export function toolsFromCatalog(resource: {path:string,body:string}): Reference[] {
  const tools:Reference[]=[]
  let fields:string[]=[]
  let cells:string[]|null=null
  for(const token of parser.parse(resource.body,{})){
    if(token.type==='table_open') fields=[]
    if(token.type==='tr_open') cells=[]
    if(token.type==='inline'&&cells) cells.push(token.content.trim())
    if(token.type!=='tr_close'||!cells) continue
    const [id,usage]=cells
    if(id==='tool_id') fields=cells
    else if(fields.length && id){
      if(tools.some(t=>t.id===id)) throw new Error('工具编号重复 · '+id)
      const title=names[id]||id
      const content=['# '+title,'工具 ID · `'+id+'`',usage]
      for(let i=2;i<fields.length;i++) if(cells[i]) content.push('### '+fields[i],cells[i])
      tools.push({kind:'tool',id,toolId:id,title,path:resource.path,description:usage,content:content.join('\n\n')})
    }
    cells=null
  }
  if(!tools.length) throw new Error('本机工具目录没有可读的 tool_id 条目。')
  return tools
}