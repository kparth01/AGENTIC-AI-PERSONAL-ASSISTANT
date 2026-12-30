export type Role = 'user' | 'assistant' | 'system'

export interface Message {
  role: Role
  content: string
  timestamp: number
  sessionId?: string
  images?: string[]
  sources?: Source[]
  usage?: Usage
}

export interface Source {
  kind: 'web' | 'pdf' | 'browser' | 'search'
  url: string
  title: string
  tokens?: number
}

export interface Usage {
  model_calls: number
  input_tokens: number
  output_tokens: number
  cache_read_tokens: number
  cache_write_tokens: number
  web_searches: number
  search_result_tokens: number
  pages_read: number
  page_tokens: number
  total_tokens: number
}

export interface ChatResponse {
  reply: string,
  topic: string,
  images?: string[]
}

export interface ChatHistory {
  topics: []
}

export interface ChatMsgHistory {
  topic: string,
  messages: []
  session_id: string
}