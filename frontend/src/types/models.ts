export type Role = 'user' | 'assistant' | 'system'

export interface Message {
  role: Role
  content: string
  timestamp: number
  sessionId?: string
  images?: string[]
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