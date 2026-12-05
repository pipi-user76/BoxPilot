export interface WorkspaceRecord {
  id: string;
  owner_id: string;
  name: string;
  description: string;
  folder_id?: string | null;
  resource_count: number;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceFolderRecord {
  id: string;
  owner_id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

export interface ResourceFileEntry {
  path: string;
  sha256: string;
  size_bytes: number;
  mime: string;
  role: string;
  truncated: boolean;
  hint: string;
  headings: string[];
  columns: string[];
  top_keys: string[];
  page_count?: number | null;
  row_count?: number | null;
}

export interface WorkspaceResourceRecord {
  id: string;
  workspace_id: string;
  owner_id: string;
  kind: string;
  title: string;
  current_revision: string;
  source_task_id?: string | null;
  brief: string;
  files: ResourceFileEntry[];
  created_at: string;
  updated_at: string;
}

export interface WorkspaceMemoryRecord {
  workspace_id: string;
  content: string;
  char_count: number;
  max_chars: number;
  updated_at?: string | null;
}

export interface WorkspaceWikiPageRecord {
  revision?: string;
  is_draft?: boolean;
  workspace_id: string;
  slug: string;
  title: string;
  content: string;
  char_count: number;
  updated_at?: string | null;
}

export interface WorkspaceRunCheckpointRecord {
  available: boolean;
  run_id: string;
  checkpoint_id?: string | null;
  ts?: string | null;
  steps_used?: number;
  status?: string;
  soft_budget_triggered?: boolean;
}

export interface SkillMetaRecord {
  name: string;
  version: string;
  description: string;
  triggers: string[];
  compatibility: string;
  recommended_max_steps: number;
  status: string;
  content_hash: string;
  upstream_commit?: string | null;
  license: string;
}

export interface AgentEventRecord {
  id: string;
  run_id: string;
  sequence: number;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface AgentArtifactRecord {
  id: string;
  workspace_id: string;
  run_id: string;
  owner_id: string;
  filename: string;
  relative_path: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  kind: string;
  pinned?: boolean;
  auto_archive_notice?: string;
  created_at: string;
}

export interface BoundKbSummary {
  id: string;
  name: string;
  stale_topic_count: number;
}

export interface WorkspaceKnowledgeSettings {
  kb_ids: string[];
  auto_archive_pinned: boolean;
  auto_archive_kb_id: string;
  bound_kb_summaries?: BoundKbSummary[];
}

export interface ArchiveProposalRecord {
  id: string;
  workspace_id: string;
  kb_id: string;
  kb_name?: string;
  artifact_id: string;
  sha256: string;
  status: string;
  document_id?: string | null;
  affected_topics?: string[];
}

export interface KbLinkedWorkspacesResponse {
  kb_id: string;
  workspaces: { id: string; name: string; updated_at: string }[];
  archived_sources: Record<
    string,
    {
      proposal_id: string;
      workspace_id: string;
      workspace_name: string;
      workspace_exists: boolean;
      artifact_id: string;
    }
  >;
}

export interface KbRecommendation {
  id: string;
  name: string;
  note: string;
  score: number;
  reason: string;
}

export interface AgentEvidenceRecord {
  evidence_id: string;
  resource_id: string;
  revision_id: string;
  title: string;
  filename: string;
  sha256: string;
  locator: string;
}

export interface AgentRunRecord {
  delivery?: { status: string; missing?: string[] };
  id: string;
  workspace_id: string;
  owner_id: string;
  conversation_id: string;
  question: string;
  status: string;
  answer: string;
  activated_skills: string[];
  steps_used: number;
  soft_budget_triggered: boolean;
  model_used: string;
  token_usage: Record<string, number>;
  evidences: AgentEvidenceRecord[];
  artifacts: AgentArtifactRecord[];
  events: AgentEventRecord[];
  error_code?: string | null;
  error_message?: string | null;
  created_at: string;
  finished_at?: string | null;
}

export interface AgentRunCreatePayload {
  draft_id?: string;
  draft_ids?: string[];
  request_id?: string;
  replace_run_id?: string;
  delivery_mode?: 'reply' | 'report';
  question: string;
  conversation_id?: string;
  resource_ids?: string[] | null;
  preferred_skill?: string | null;
  model_tier?: 'auto' | 'fast' | 'strong';
}
