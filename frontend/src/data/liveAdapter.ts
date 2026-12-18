import type {
  AgentMessage,
  BackfillRecord,
  CollectionQuota,
  DeliveryFeedItem,
  ManualPublishTask,
  MuseAgent,
  QueueTask,
  TikTokAccountInfo,
} from '../types';

export interface LiveSnapshotSummary {
  exportedAt: string;
  counts: {
    catalog: number;
    catalog_us: number;
    inventory: number;
    dramas: number;
    accounts: number;
    tasks: number;
    performance: number;
    ctrl_task: number;
    queue_task?: number;
    agent_messages: number;
    issues: number;
  };
  agents: MuseAgent[];
  tasks: QueueTask[];
  messages: AgentMessage[];
  manualTasks: ManualPublishTask[];
  backfills: BackfillRecord[];
  accounts: TikTokAccountInfo[];
  quotas: CollectionQuota[];
  feed: DeliveryFeedItem[];
  catalogSample: any[];
  inventorySample: any[];
  manualDoc: { version: number; updatedAt: string; updatedBy: string; content: string } | null;
  manualRevisions: { version: number; updated_by: string; note: string; created_at: string }[];
  ctrlDocs: { kind: string; slug: string; title: string; content: string; version: number; updated_at: string; target_roles?: string }[];
  extraDocs: {
    skilldoc?: { title: string; content: string; rev: string; at: string };
    apidoc?: { title: string; content: string; rev: string; at: string };
    onboard_prompt?: { title: string; content: string; rev: string; at: string };
  };
  memoryBackups: { id: number; created_at: string; filename: string; size: number; file_count: number }[];
  issues: { id: number; created_at: string; type?: string; title?: string; target?: string; node_id?: string; desc_text?: string; detail?: string; status: string }[];
  hetzner: {
    cpuPct: number;
    load1: number;
    memPct: number;
    memUsedGb: number;
    memTotalGb: number;
    diskUsedGb: number;
    diskTotalGb: number;
    ffmpegCount: number;
    ts: string;
  };
}
