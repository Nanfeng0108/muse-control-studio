export type MuseState = 'working' | 'idle' | 'auth_blocked' | 'rebooting';
export type MuseRole = 'master' | 'edit' | 'cover' | 'render' | 'upload' | 'review';

export interface MuseHealth {
  pollOk: boolean;
  pollAgeSec: number;
  heartbeatAgeSec?: number | null;
  pollOnlyAgeSec?: number | null;
  messageAgeSec?: number | null;
  lastHeartbeatAt?: string | null;
  lastPollAt?: string | null;
  lastMessageAt?: string | null;
  onlineThresholdSec?: number;
  workOk: boolean;
  pid: number | null;
  freshOk: boolean;
  diskFreeGb: number;
  vmUptimeMin: number;
}

export interface MuseAgent {
  id: string; // "01" .. "20"
  name: string;
  role: MuseRole;
  roleLabel: string;
  column: 'master' | 'exec_left' | 'exec_right' | 'review';
  state: MuseState;
  progress: number; // 0..100
  accentColor: string;
  currentTaskId: string | null;
  currentTaskTitle: string | null;
  attemptId: string | null;
  elapsedMin: number;
  reviewerTargetId?: string; // "18" | "19" | "20"
  health: MuseHealth;
  blockerNote?: string;
  disabled?: boolean;
  skillSync?: {
    total: number;
    synced: number;
    outdated: number;
    missing: number;
    items: { slug: string; title: string; version: number; status: 'synced' | 'outdated' | 'missing' }[];
  };
  identitySync?: {
    roleVersion: number;
    syncedRoleVersion: number;
    handoverSyncedVersion?: number;
    handoverReady?: boolean;
    ackedRoleVersion: number;
    identityAckedAt?: string | null;
    runnerVersion?: string | null;
    minRunnerVersion: string;
    minMasterRunnerVersion?: string;
    latestRunnerVersion?: string;
    needsRunnerUpgrade: boolean;
    canBeMaster?: boolean;
    runnerUpdateAvailable?: boolean;
    status: 'acked' | 'synced' | 'pending' | 'legacy_runner';
  };
  inboxSync?: {
    ackMessageId: number;
    pollCursorId: number;
    effectiveCursorId: number;
    ackReported: boolean;
    latestMessageId: number;
    globalLatestMessageId: number;
    lagCount: number;
    oldestUnreadAgeSec: number;
    lagAlert: boolean;
    lastAckAt?: string | null;
    inboxVerified: boolean;
    inboxVerifiedAt?: string | null;
    pendingTestMsgId?: number | null;
  };
}

export type TaskStage = 'edit' | 'render' | 'review' | 'deliver' | 'gate';
export type TaskStatus =
  | 'queued'
  | 'running'
  | 'uploading'
  | 'pending_review'
  | 'done'
  | 'voided'
  | 'blocked_exclusive'
  | 'auth_blocked'
  | 'reboot_recover';

export interface QueueTask {
  id: string; // "#158"
  slug: string; // "us-fasttrack-ep04-render"
  drama: string;
  cid: string;
  region: string;
  stage: TaskStage;
  stageLabel: string;
  assignedMuseId: string;
  status: TaskStatus;
  statusLabel: string;
  progress?: number;
  sha256Verified?: boolean;
  driveUrl?: string;
  updatedAt: string;
}

export interface DeliveryFeedItem {
  id: string;
  dotColor: string;
  title: string;
  subtitle: string;
  tag: string;
  tagColor: string;
  tagBg: string;
  timeAgo: string;
  category: 'all' | 'upload' | 'blocked' | 'done' | 'review';
  fromMuseId?: string;
  toMuseId?: string;
  taskId?: string;
}

export type MessageKind = 'dispatch' | 'deliver' | 'review_pass' | 'rework' | 'alert' | 'broadcast' | 'heartbeat';

export interface AgentMessage {
  id: string;
  fromId: string; // "01".."20" | "Admin"
  fromLabel: string;
  toId: string;   // "01".."20" | "ALL" | "Delivery"
  toLabel: string;
  kind: MessageKind;
  kindLabel: string;
  drama?: string;
  taskId?: string;
  content: string;
  attachment?: string;
  replyToId?: number | null;
  broadcastTracker?: {
    total: number;
    replied: { id: string; name: string; replyMsgId: number; at: string }[];
    missing: { id: string; name: string }[];
  };
  timestamp: string;
}

export interface CollectionQuota {
  id: string;
  drama: string;
  cid: string;
  cutSec: number;
  limitSec: number;
  pct: number;
  episodes: string;
}

export interface ManualPublishTask {
  id: number;
  date: string;
  account: string;
  region: string;
  dramaTitle: string; // Exact inventory title for plugin matching
  hasCover: boolean;
  hasCopy: boolean;
  driveLink?: string;
  coverLink?: string;
  pluginStatus: 'waiting_plugin' | 'uploaded_pending_check' | 'published';
  publishStatus: '未提交' | '已提交';
  videoStatus: '正常' | '待检' | '异常';
  tiktokUrl: string;
  note: string;
  driveFileId: string;
}

export interface BackfillRecord {
  id: string;
  drama: string;
  account: string;
  publishDate: string;
  cleanUrl: string; // Query params stripped
  hasOrder: boolean;
  views: number;
  downloads: number;
  retention: number;
  revenue: number;
  backfilled: string;
}

export type ReviewTileStatus = 'waiting' | 'reviewing' | 'rework';

export interface ReviewTile {
  id: string;
  slotIndex: number; // 0..99 in 10x10 ceramic matrix
  taskId?: string | null;
  producerId: string; // e.g. "02", "03", "04", "06", "08", "09", "10"
  color: string;
  drama: string;
  ep: string;
  status: ReviewTileStatus;
  reviewStage?: 'draft' | 'final';
  reviewerId?: string; // "05" | "07"
  driveUrl?: string;
}

export interface TikTokAccountInfo {
  handle: string;
  region: string;
  status: '活跃' | '停用' | '僵尸待核';
  todayCount: number; // Target: exactly 2 different dramas/day
  publishedDramas: { drama: string; count: number }[];
  homepageUrl: string;
  note: string;
}
