/**
 * Clean API client for Muse Control Studio (Pure Pull V1.2 Backend).
 */

const TOKEN_STORAGE_KEY = 'muse_cp_token';

export function getSavedToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY) || localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function saveToken(token: string, remember: boolean): void {
  try {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    if (remember) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function clearToken(): void {
  try {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    sessionStorage.removeItem('muse_cp_auth');
    localStorage.removeItem('muse_cp_auth');
  } catch {
    // ignore
  }
}

async function apiFetch<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getSavedToken();
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  if (init.body && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  const resp = await fetch(path, {
    ...init,
    headers,
    credentials: 'include',
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      detail = err.detail || detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return resp.json();
}

export const api = {
  authStatus: () =>
    apiFetch<{ ok: boolean; setupRequired: boolean; adminName: string }>('/api/auth/status'),

  setup: (password: string, confirm_password: string, remember: boolean) =>
    apiFetch<{ ok: boolean; username: string; token: string; expires_at: string }>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ password, confirm_password, remember }),
    }),

  login: (password: string, remember: boolean) =>
    apiFetch<{ ok: boolean; username: string; token: string; expires_at: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password, remember }),
    }),

  logout: () => apiFetch('/api/auth/logout', { method: 'POST' }),

  me: () => apiFetch<{ ok: boolean; username: string }>('/api/auth/me'),

  bootstrap: (lite: boolean = false) => apiFetch<any>(lite ? '/api/bootstrap?lite=1' : '/api/bootstrap'),

  listManualTasks: (params: {
    account?: string;
    date?: string;
    publish_status?: string;
    video_status?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.account && params.account !== 'ALL') qs.set('account', params.account);
    if (params.date && params.date !== 'ALL') qs.set('date', params.date);
    if (params.publish_status && params.publish_status !== 'ALL') qs.set('publish_status', params.publish_status);
    if (params.video_status && params.video_status !== 'ALL') qs.set('video_status', params.video_status);
    if (params.q && params.q.trim()) qs.set('q', params.q.trim());
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    return apiFetch<{
      tasks: any[];
      total: number;
      pending_total: number;
      dates: string[];
      accounts: string[];
      limit: number;
      offset: number;
    }>(`/api/publish/manual-tasks?${qs.toString()}`);
  },

  listPerformance: (params: {
    account?: string;
    date?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.account && params.account !== 'ALL') qs.set('account', params.account);
    if (params.date && params.date !== 'ALL') qs.set('date', params.date);
    if (params.q && params.q.trim()) qs.set('q', params.q.trim());
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    return apiFetch<{
      records: any[];
      total: number;
      all_total: number;
      dates: string[];
      accounts: string[];
      limit: number;
      offset: number;
    }>(`/api/publish/performance?${qs.toString()}`);
  },

  listCatalog: (params: { region?: string; grade?: string; q?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params.region && params.region !== 'ALL') qs.set('region', params.region);
    if (params.grade && params.grade !== 'ALL') qs.set('grade', params.grade);
    if (params.q && params.q.trim()) qs.set('q', params.q.trim());
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    return apiFetch<{
      items: any[];
      filtered_total: number;
      total: number;
      us_total: number;
      limit: number;
      offset: number;
    }>(`/api/assets/catalog?${qs.toString()}`);
  },

  listInventory: (params: { q?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params.q && params.q.trim()) qs.set('q', params.q.trim());
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    return apiFetch<{
      items: any[];
      filtered_total: number;
      total: number;
      limit: number;
      offset: number;
    }>(`/api/assets/inventory?${qs.toString()}`);
  },

  // Nodes
  onboardNode: (payload: { node_id?: string; role_key: 'master' | 'edit' | 'supply' | 'review'; accent_color?: string }) =>
    apiFetch<{ node: any; token: string; token_preview: string }>('/api/nodes/onboard', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  changeNodeRole: (nodeId: string, role_key: 'edit' | 'supply' | 'review') =>
    apiFetch<{ node: any }>(`/api/nodes/${encodeURIComponent(nodeId)}/role`, {
      method: 'PATCH',
      body: JSON.stringify({ role_key }),
    }),

  promoteMaster: (
    nodeId: string,
    payload: {
      demote_old_master_to: 'edit' | 'supply' | 'review';
      in_flight_action?: 'requeue' | 'abort';
      force_offline?: boolean;
    }
  ) =>
    apiFetch<{
      ok: boolean;
      org_version: number;
      new_master: any;
      old_master: any | null;
      requeued_tasks: string[];
      handover_notice: string;
    }>(`/api/nodes/${encodeURIComponent(nodeId)}/promote-master`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  rotateNodeToken: (nodeId: string) =>
    apiFetch<{ node_id: string; token: string; token_preview: string }>(
      `/api/nodes/${encodeURIComponent(nodeId)}/rotate-token`,
      { method: 'POST' }
    ),

  toggleNodeDisabled: (nodeId: string) =>
    apiFetch<{ node: any }>(`/api/nodes/${encodeURIComponent(nodeId)}/toggle-disabled`, {
      method: 'POST',
    }),

  deleteNode: (nodeId: string) =>
    apiFetch<{ ok: boolean; deleted_node_id: string; cleaned_pending_tests?: number }>(
      `/api/nodes/${encodeURIComponent(nodeId)}`,
      { method: 'DELETE' }
    ),

  authorizeNode: (nodeId: string) =>
    apiFetch<{ node: any }>(`/api/nodes/${encodeURIComponent(nodeId)}/authorize`, {
      method: 'POST',
    }),

  reassignNode: (nodeId: string) =>
    apiFetch(`/api/nodes/${encodeURIComponent(nodeId)}/reassign`, { method: 'POST' }),

  sendNodeInboxTest: (nodeId: string) =>
    apiFetch<{ ok: boolean; node_id: string; test_message_id: number; test_code: string; node: any }>(
      `/api/nodes/${encodeURIComponent(nodeId)}/inbox-test`,
      { method: 'POST' }
    ),

  // Tasks & 10x10 Review Matrix
  voidTask: (taskId: string) =>
    apiFetch(`/api/tasks/${encodeURIComponent(taskId)}/void`, { method: 'POST' }),

  passTaskReview: (taskId: string) =>
    apiFetch(`/api/tasks/${encodeURIComponent(taskId)}/pass-review`, { method: 'POST' }),

  passReviewTile: (tileId: string) =>
    apiFetch<{ ok: boolean; tiles: any[] }>(`/api/review-tiles/${encodeURIComponent(tileId)}/pass`, {
      method: 'POST',
    }),

  reworkReviewTile: (tileId: string) =>
    apiFetch<{ ok: boolean; tiles: any[] }>(`/api/review-tiles/${encodeURIComponent(tileId)}/rework`, {
      method: 'POST',
    }),

  // Comms
  sendBroadcast: (target_id: string, content: string, reply_to_id?: number) =>
    apiFetch<{ ok: boolean; message: any }>('/api/messages/broadcast', {
      method: 'POST',
      body: JSON.stringify({ target_id, content, ...(reply_to_id ? { reply_to_id } : {}) }),
    }),

  // Publish closed loop
  backfillManualTask: (taskId: number, raw_url: string) =>
    apiFetch<{ ok: boolean; cleanUrl: string; stripped: boolean; duplicate: boolean; updated?: boolean; task?: any }>(
      `/api/publish/manual-tasks/${taskId}/backfill`,
      {
        method: 'POST',
        body: JSON.stringify({ raw_url }),
      }
    ),

  clearManualTaskBackfill: (taskId: number) =>
    apiFetch<{ ok: boolean; clearedUrl: string; task: any }>(
      `/api/publish/manual-tasks/${taskId}/backfill`,
      {
        method: 'DELETE',
      }
    ),

  toggleVideoStatus: (taskId: number) =>
    apiFetch<{ ok: boolean; videoStatus: '正常' | '待检' | '异常' }>(
      `/api/publish/manual-tasks/${taskId}/video-status`,
      { method: 'PATCH' }
    ),

  createAccount: (payload: { handle: string; region: string; nickname: string; daily_limit: number }) =>
    apiFetch<{ ok: boolean; account: any }>('/api/publish/accounts', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteAccount: (handle: string) =>
    apiFetch<{ ok: boolean; handle: string }>(`/api/publish/accounts/${encodeURIComponent(handle)}`, {
      method: 'DELETE',
    }),

  upsertCatalog: (items: { cid: string; title: string; region?: string; grade?: string; episodes?: number; tags?: string }[]) =>
    apiFetch<{ ok: boolean; inserted: number }>('/api/assets/catalog', {
      method: 'POST',
      body: JSON.stringify({ items }),
    }),

  // Docs & Skills online editor
  createDoc: (payload: { slug: string; kind: 'skill' | 'rule'; title: string; target_roles: string; content: string }) =>
    apiFetch<{ ok: boolean; doc: any }>('/api/docs', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateDoc: (slug: string, content: string, note: string = '', target_roles?: string) =>
    apiFetch<{ ok: boolean; doc: any }>(`/api/docs/${encodeURIComponent(slug)}`, {
      method: 'PUT',
      body: JSON.stringify({ content, note, target_roles }),
    }),

  deleteDoc: (slug: string) =>
    apiFetch<{ ok: boolean; slug: string }>(`/api/docs/${encodeURIComponent(slug)}`, {
      method: 'DELETE',
    }),

  // Google Drive Cloud Storage
  getGDriveConfig: () =>
    apiFetch<{
      configured: boolean;
      authorized: boolean;
      client_id: string;
      client_secret: string;
      has_secret: boolean;
      refresh_token: string;
      folder_id: string;
      proxy_url: string;
      account_email: string;
    }>('/api/storage/gdrive/config'),

  saveGDriveConfig: (payload: {
    client_id: string;
    client_secret?: string;
    folder_id: string;
    proxy_url?: string;
    refresh_token?: string;
    account_email?: string;
  }) =>
    apiFetch<{ ok: boolean; configured: boolean; authorized?: boolean }>('/api/storage/gdrive/config', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  getGDriveAuthUrl: () => apiFetch<{ auth_url: string; redirect_uri: string }>('/api/storage/gdrive/auth-url'),

  testGDrive: () =>
    apiFetch<{ ok: boolean; account_email: string; folder_id: string; file_id: string }>('/api/storage/gdrive/test', {
      method: 'POST',
    }),
};
