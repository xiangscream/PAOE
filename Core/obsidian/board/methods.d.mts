import type { Reference } from './toolCatalog'

export function registeredTools(): Promise<{ path: string, body: string }>
export function methods(kind: 'workflow' | 'skill' | 'tool'): Promise<Reference[]>
