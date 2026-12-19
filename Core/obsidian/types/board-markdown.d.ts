// The board bundles the vendored Markdown parser. Only table tokens are consumed.
declare module 'tool-markdown' {
  export default function MarkdownIt(options: { html: boolean }): {
    parse(text: string, env: object): Array<{ type: string, content: string }>
  }
}
