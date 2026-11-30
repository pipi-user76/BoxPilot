export interface KnowledgeBaseCreate {
  name: string;
  note?: string;
}

export interface KnowledgeBaseRename {
  name: string;
}

export interface KnowledgeBaseRecord {
  id: string;
  name: string;
  note: string;
  owner_id: string;
  created_at: string;
}

export interface KbDocumentRecord {
  id: string;
  kb_id: string;
  task_id: string | null;
  title: string;
  url: string;
  content: string;
  chunk_count: number;
  created_at: string;
  artifact_name: string | null;
  kind: string;
  orphaned: boolean;
}

export interface KbDocumentSummary {
  id: string;
  kb_id: string;
  task_id: string | null;
  title: string;
  url: string;
  preview: string;
  chunk_count: number;
  created_at: string;
  artifact_name: string | null;
  kind: string;
  orphaned: boolean;
}

export interface TaskKbDocument {
  kb_id: string;
  kb_name: string;
  document_id: string;
}

export interface KbDocumentCreate {
  task_id?: string | null;
  title?: string;
  url?: string;
  content?: string;
}

export interface KbTaskIngestRequest {
  task_id: string;
  artifacts?: string[];
  include_chat?: boolean;
}

export interface KbCitation {
  index: number;
  document_id: string;
  title: string;
  url: string;
  snippet: string;
  heading: string;
  used: boolean;
}

export interface KbAskRequest {
  question: string;
  top_k?: number;
  min_score?: number;
  conversation_id?: string;
  use_history?: boolean;
  document_ids?: string[];
  kinds?: string[];
}

export interface KbAnswer {
  answer: string;
  citations: KbCitation[];
  message_id: string;
}

export interface KbMessageRecord {
  id: string;
  kb_id: string;
  question: string;
  answer: string;
  citations: KbCitation[];
  conversation_id: string;
  created_at: string;
}

export interface KbConversationSummary {
  id: string;
  title: string;
  count: number;
  updated_at: string;
  created_at?: string;
  kb_id?: string;
  /** @deprecated Legacy alias; backend returns `id` */
  conversation_id?: string;
  /** @deprecated Legacy alias; backend returns `count` */
  message_count?: number;
  /** @deprecated Legacy alias; backend returns `updated_at` */
  last_at?: string;
}
