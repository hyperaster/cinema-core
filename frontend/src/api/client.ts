import type {
  AnimeCalendarGroup,
  AuthMeResponse,
  ChannelDownloadsResponse,
  DiscoverResponse,
  DownloadTask,
  IndexerItem,
  IndexerPayload,
  InventoryResponse,
  MediaItem,
  MediaKpiSummary,
  MediaServerLibrary,
  MediaType,
  SettingsData,
  SmartSearchResponse,
  SubscriptionItem,
  SubscriptionPayload,
  SystemStatus,
} from './types';

let onAuthRequired: ((setupRequired: boolean) => void) | null = null;

export function setOnAuthRequired(cb: ((setupRequired: boolean) => void) | null) {
  onAuthRequired = cb;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
  });

  const text = await res.text();
  let data: Record<string, unknown> = {};
  if (text) {
    try {
      data = JSON.parse(text) as Record<string, unknown>;
    } catch {
      throw new Error(`响应格式异常 (${res.status})`);
    }
  }

  if (res.status === 401) {
    if (onAuthRequired && !url.startsWith('/api/auth/login')) {
      onAuthRequired(Boolean(data.setup_required));
    }
    throw new Error(String(data.error || '请先登录'));
  }

  if (!res.ok) {
    throw new Error(String(data.error || `请求失败 (${res.status})`));
  }

  return data as unknown as T;
}

export function posterProxyUrl(rawUrl: string, thumb = true): string {
  const url = (rawUrl || '').trim();
  if (!url) return '';
  if (url.startsWith('data:') || url.startsWith('blob:')) return url;
  // Same-origin backend assets (e.g. Emby /api/media-server/image/<id>) must not be re-proxied.
  if (url.startsWith('/') && !url.startsWith('//')) return url;
  const target = url.startsWith('//') ? `https:${url}` : url;
  return `/api/poster?url=${encodeURIComponent(target)}&thumb=${thumb ? '1' : '0'}`;
}

export const cinemaApi = {
  // Auth
  authStatus: () => request<{ setup_required: boolean }>('/api/auth/status'),
  authMe: () => request<AuthMeResponse>('/api/auth/me'),
  authSetup: (username: string, password: string) =>
    request<AuthMeResponse>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  authLogin: (username: string, password: string) =>
    request<AuthMeResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  authLogout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  changeUsername: (username: string) =>
    request<AuthMeResponse>('/api/auth/username', {
      method: 'POST',
      body: JSON.stringify({ username }),
    }),
  changePassword: (current_password: string, new_password: string) =>
    request<AuthMeResponse>('/api/auth/password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password }),
    }),

  // System & Settings
  systemStatus: () => request<SystemStatus>('/api/system/status'),
  getSettings: () => request<{ settings: SettingsData; previews: Record<string, string> }>('/api/settings'),
  saveSettings: (payload: Partial<SettingsData> & Record<string, unknown>) =>
    request<{ settings: SettingsData; previews: Record<string, string> }>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  previewTemplates: (payload: Record<string, unknown>) =>
    request<{ previews: Record<string, string> }>('/api/settings/preview-templates', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  previewItemPath: (payload: Record<string, unknown>) =>
    request<{ path: string }>('/api/settings/preview-item-path', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  testQb: () => request<{ ok: boolean; message: string }>('/api/settings/test-qb', { method: 'POST' }),
  testTmdb: () => request<{ ok: boolean; message: string }>('/api/settings/test-tmdb', { method: 'POST' }),
  testBgm: () => request<{ ok: boolean; message: string }>('/api/settings/test-bgm', { method: 'POST' }),
  testMediaServer: (draft?: Record<string, unknown>) =>
    request<{ ok: boolean; message: string }>('/api/settings/test-media-server', {
      method: 'POST',
      body: JSON.stringify(draft || {}),
    }),
  listMediaServerLibraries: (draft?: Record<string, unknown>) =>
    draft
      ? request<{ ok: boolean; libraries: MediaServerLibrary[]; message?: string }>(
          '/api/settings/media-server/libraries',
          { method: 'POST', body: JSON.stringify(draft) },
        )
      : request<{ ok: boolean; libraries: MediaServerLibrary[]; message?: string }>(
          '/api/settings/media-server/libraries',
        ),
  refreshMediaServer: () =>
    request<{ ok: boolean; message: string }>('/api/settings/media-server/refresh', { method: 'POST' }),
  testNtfy: (payload?: Record<string, unknown>) =>
    request<{ ok: boolean; message: string }>('/api/settings/test-ntfy', {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),

  // Indexers
  listIndexers: () => request<{ items: IndexerItem[] }>('/api/indexers'),
  createIndexer: (payload: IndexerPayload) =>
    request<{ item: IndexerItem }>('/api/indexers', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateIndexer: (id: number, payload: Partial<IndexerPayload>) =>
    request<{ item: IndexerItem }>(`/api/indexers/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteIndexer: (id: number) =>
    request<{ ok: boolean }>(`/api/indexers/${id}`, { method: 'DELETE' }),
  testIndexer: (id: number) =>
    request<{ ok: boolean; latency_ms: number; sample_count: number; message: string }>(
      `/api/indexers/${id}/test`,
      { method: 'POST' },
    ),
  testIndexerDraft: (payload: IndexerPayload) =>
    request<{ ok: boolean; latency_ms: number; sample_count: number; message: string }>(
      '/api/indexers/test-draft',
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  testAllIndexers: () =>
    request<{
      ok: boolean;
      total: number;
      passed: number;
      failed: number;
      results: Array<{ id: number; name: string; ok: boolean; latency_ms: number; message: string }>;
    }>('/api/indexers/test-all', { method: 'POST' }),
  smartSearchMedia: (
    body: {
      media_type: MediaType;
      title: string;
      original_title?: string;
      year?: string;
      season?: number;
      anime_kind?: string;
      season_episode_count?: number;
      season_episode_offset?: number;
      english_title?: string;
      tmdb_id?: string;
      imdb_id?: string;
      aliases?: string[];
      custom_query?: string;
      bgm_id?: string;
    },
    signal?: AbortSignal,
  ) =>
    request<SmartSearchResponse>('/api/indexers/smart-search', {
      method: 'POST',
      body: JSON.stringify(body),
      signal,
    }),

  // Media Channels
  mediaSummary: (mediaType: MediaType, signal?: AbortSignal) =>
    request<{ summary: MediaKpiSummary }>(`/api/media/${mediaType}/summary`, { signal }),
  mediaInventory: (mediaType: MediaType, params: Record<string, string>, signal?: AbortSignal) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== '') qs.set(k, v);
    }
    const q = qs.toString();
    return request<InventoryResponse>(`/api/media/${mediaType}/inventory${q ? `?${q}` : ''}`, { signal });
  },
  mediaDownloads: (mediaType: MediaType, signal?: AbortSignal) =>
    request<ChannelDownloadsResponse>(`/api/media/${mediaType}/downloads`, { signal }),
  discoverMedia: (mediaType: MediaType, params: Record<string, string>, signal?: AbortSignal) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== '') qs.set(k, v);
    }
    return request<DiscoverResponse>(`/api/media/${mediaType}/discover?${qs.toString()}`, { signal });
  },
  mediaDetail: (mediaType: MediaType, id: string, source = '', animeKind = '') => {
    const qs = new URLSearchParams();
    if (source) qs.set('source', source);
    if (animeKind) qs.set('anime_kind', animeKind);
    const q = qs.toString();
    return request<{ item: MediaItem }>(
      `/api/media/${mediaType}/detail/${encodeURIComponent(id)}${q ? `?${q}` : ''}`,
    );
  },
  animeCalendar: (weekday?: number, signal?: AbortSignal) =>
    request<{ groups: AnimeCalendarGroup[]; total: number }>(
      `/api/media/anime/calendar${weekday ? `?weekday=${weekday}` : ''}`,
      { signal },
    ),

  // Tasks & Organize
  createTask: (payload: Record<string, unknown>) =>
    request<{ task: DownloadTask }>('/api/tasks', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  syncTasks: () =>
    request<{ checked: number; organized: number }>('/api/tasks/sync', { method: 'POST' }),
  organizeTask: (taskId: number, payload: Record<string, unknown> = {}) =>
    request<{ task: DownloadTask; task_deleted?: boolean }>(`/api/tasks/${taskId}/organize`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  repushTask: (taskId: number) =>
    request<{ ok: boolean; task: DownloadTask }>(`/api/tasks/${taskId}/repush`, { method: 'POST' }),
  deleteTask: (taskId: number, opts?: { deleteTorrent?: boolean; deleteFiles?: boolean }) => {
    const qs = new URLSearchParams();
    if (opts?.deleteTorrent) qs.set('delete_torrent', '1');
    if (opts?.deleteFiles) qs.set('delete_files', '1');
    const q = qs.toString();
    return request<{ ok: boolean }>(`/api/tasks/${taskId}${q ? `?${q}` : ''}`, { method: 'DELETE' });
  },
  deleteDownloaderTorrent: (payload: { hash: string; delete_files?: boolean; task_id?: number }) =>
    request<{ ok: boolean; hash?: string; task_deleted?: boolean }>('/api/downloads/delete-torrent', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  boostTorrentTrackers: (hash: string) =>
    request<{ ok: boolean; hash: string; added: number; message: string }>(
      '/api/downloads/boost-trackers',
      {
        method: 'POST',
        body: JSON.stringify({ hash }),
      },
    ),

  // Subscriptions
  listSubscriptions: (
    params: { media_type?: string; status?: string; anime_kind?: string; include_library?: boolean } = {},
    options?: { signal?: AbortSignal },
  ) => {
    const qs = new URLSearchParams();
    if (params.media_type) qs.set('media_type', params.media_type);
    if (params.status) qs.set('status', params.status);
    if (params.anime_kind) qs.set('anime_kind', params.anime_kind);
    if (params.include_library) qs.set('include_library', '1');
    const q = qs.toString();
    return request<{ items: SubscriptionItem[]; stalled_days: number }>(
      `/api/subscriptions${q ? `?${q}` : ''}`,
      options?.signal ? { signal: options.signal } : undefined,
    );
  },
  syncLibrarySubscriptions: (mediaType?: string) =>
    request<{ checked: number; updated: number; resolved_totals: number; in_library: number; media_server_configured: boolean }>(
      '/api/subscriptions/sync-library',
      { method: 'POST', body: JSON.stringify({ media_type: mediaType || '' }) },
    ),
  createSubscription: (payload: SubscriptionPayload) =>
    request<{ item: SubscriptionItem }>('/api/subscriptions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateSubscription: (id: number, payload: Partial<SubscriptionPayload>) =>
    request<{ item: SubscriptionItem }>(`/api/subscriptions/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteSubscription: (id: number) =>
    request<{ ok: boolean }>(`/api/subscriptions/${id}`, { method: 'DELETE' }),
  checkAllSubscriptions: (mediaType?: string) =>
    request<{ checked: number; dispatched: number; errors: Array<{ id: number; title: string; error: string }> }>(
      '/api/subscriptions/check-all',
      { method: 'POST', body: JSON.stringify({ media_type: mediaType || '' }) },
    ),
};
