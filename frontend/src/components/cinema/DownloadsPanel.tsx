import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  ChannelDownloadItem,
  ChannelDownloadsResponse,
  MediaType,
  OrganizeLog,
} from '../../api/types';
import { Button, OptionGroup, Panel, SearchBar, useDialog, useToast } from '../endfield';

interface DownloadsPanelProps {
  mediaType: MediaType;
  refreshSignal?: number;
  onChanged?: () => void;
}

type FilterKey = '' | 'active' | 'warning' | 'organized' | 'logs';

const FILTER_OPTIONS: Array<{ value: FilterKey; label: string }> = [
  { value: '', label: '全部' },
  { value: 'active', label: '进行中' },
  { value: 'warning', label: '异常' },
  { value: 'organized', label: '已入库' },
  { value: 'logs', label: '入库日志' },
];

const EMPTY_ITEMS: ChannelDownloadItem[] = [];

function fmtSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '—';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${Math.round(bytes)} B`;
}

function fmtSpeed(bps: number): string {
  if (!bps || bps <= 0) return '0 KB/S';
  if (bps >= 1024 ** 3) return `${(bps / 1024 ** 3).toFixed(2)} GB/S`;
  if (bps >= 1024 ** 2) return `${(bps / 1024 ** 2).toFixed(2)} MB/S`;
  if (bps >= 1024) return `${(bps / 1024).toFixed(1)} KB/S`;
  return `${Math.round(bps)} B/S`;
}

function fmtEta(sec: number): string {
  if (!sec || sec <= 0 || sec >= 8640000) return '—';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  if (h > 0) return `${h}H ${m}M`;
  if (m > 0) return `${m}M ${s}S`;
  return `${s}S`;
}

function fmtDateTime(ts: number): string {
  if (!ts || ts <= 0) return '—';
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(
    d.getMinutes(),
  )}:${pad(d.getSeconds())}`;
}

function isDownloadWarning(item: ChannelDownloadItem): boolean {
  return Boolean(
    item.dl_warning ||
      item.missing_in_downloader ||
      item.status === 'failed' ||
      item.status === 'manual',
  );
}

function itemCategory(item: ChannelDownloadItem): FilterKey {
  if (item.status === 'organized') return 'organized';
  if (isDownloadWarning(item)) return 'warning';
  return 'active';
}

function badgeCls(label: string, warning: boolean, status: string): string {
  if (label === '文件缺失' || label === '下载出错') {
    return 'text-[var(--danger)] border-[var(--danger)]';
  }
  if (label === '获取元数据' || label === '等待做种' || label === '已暂停' || label === '排队校验') {
    return warning ? 'text-[var(--warn)] border-[var(--warn)]' : 'text-[var(--text-2)] border-[var(--border-strong)]';
  }
  if (label === '已完成/做种') return 'text-[var(--ok)] border-[var(--ok)]';
  if (label === '下载中') return 'text-[var(--accent-tag-fg)] border-[var(--accent-ui)]';
  if (label === '未在下载器中' || status === 'failed') {
    return 'text-[var(--danger)] border-[var(--danger)]';
  }
  return warning ? 'text-[var(--warn)] border-[var(--warn)]' : 'text-[var(--text-2)] border-[var(--border-strong)]';
}

function resolveStateBadge(item: ChannelDownloadItem): { label: string; cls: string } {
  const status = item.status;
  if (item.orphan_in_downloader || item.task_id === 0) {
    const label =
      item.dl_state_label ||
      (status === 'seeding' ? '已完成/做种' : status === 'failed' ? '下载出错' : '下载中');
    return { label, cls: badgeCls(label, Boolean(item.dl_warning), status) };
  }
  if (status === 'organized') return { label: '已入库', cls: 'text-[var(--ok)] border-[var(--ok)]' };
  if (status === 'organizing') {
    return { label: '整理中', cls: 'text-[var(--accent-tag-fg)] border-[var(--accent-ui)]' };
  }
  if (status === 'manual') return { label: '待核对', cls: 'text-[var(--warn)] border-[var(--warn)]' };
  if (status === 'failed') {
    if (item.in_downloader && item.dl_state_label) {
      return {
        label: item.dl_state_label,
        cls: badgeCls(item.dl_state_label, true, status),
      };
    }
    return { label: '整理失败', cls: 'text-[var(--danger)] border-[var(--danger)]' };
  }
  if (item.missing_in_downloader) {
    return { label: '未在下载器中', cls: 'text-[var(--danger)] border-[var(--danger)]' };
  }
  if (item.in_downloader && item.dl_state_label) {
    return {
      label: item.dl_state_label,
      cls: badgeCls(item.dl_state_label, Boolean(item.dl_warning), status),
    };
  }
  return { label: '下载中', cls: 'text-[var(--accent-tag-fg)] border-[var(--accent-ui)]' };
}

export function DownloadsPanel({ mediaType, refreshSignal = 0, onChanged }: DownloadsPanelProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [data, setData] = useState<ChannelDownloadsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadErr, setLoadErr] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [retryingId, setRetryingId] = useState(0);
  const [repushingId, setRepushingId] = useState(0);
  const [boostingHash, setBoostingHash] = useState('');
  const [deletingKey, setDeletingKey] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [filter, setFilter] = useState<FilterKey>('');
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const inFlightRef = useRef(false);

  const load = useCallback(
    async (opts?: { manual?: boolean }) => {
      if (inFlightRef.current && !opts?.manual) return;
      const seq = ++seqRef.current;
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      inFlightRef.current = true;
      if (opts?.manual) setRefreshing(true);
      try {
        const res = await cinemaApi.mediaDownloads(mediaType, ctrl.signal);
        if (ctrl.signal.aborted || seq !== seqRef.current) return;
        setData(res);
        setLoadErr('');
      } catch (e) {
        if (ctrl.signal.aborted || seq !== seqRef.current || (e instanceof DOMException && e.name === 'AbortError')) {
          return;
        }
        setLoadErr(e instanceof Error ? e.message : String(e));
      } finally {
        if (seq === seqRef.current) {
          inFlightRef.current = false;
          if (!ctrl.signal.aborted) {
            setLoading(false);
            setRefreshing(false);
          }
        }
      }
    },
    [mediaType],
  );

  useEffect(() => {
    void load();
  }, [load, refreshSignal]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      inFlightRef.current = false;
    };
  }, []);

  const liveActive = data?.counts?.live_active ?? 0;
  useEffect(() => {
    const interval = liveActive > 0 ? 5000 : 20000;
    const timer = window.setInterval(() => {
      void load();
    }, interval);
    return () => window.clearInterval(timer);
  }, [load, liveActive]);

  const handleSync = async () => {
    setSyncing(true);
    try {
      const res = await cinemaApi.syncTasks();
      toast(`已同步 ${res.checked} 项进行中任务，完成入库 ${res.organized} 项`);
      await load({ manual: true });
      onChanged?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSyncing(false);
    }
  };

  const handleRetry = async (item: ChannelDownloadItem) => {
    if (item.task_id <= 0) return;
    setRetryingId(item.task_id);
    try {
      const res = await cinemaApi.organizeTask(item.task_id);
      if (res.task?.status === 'organized') {
        toast(
          res.task_deleted
            ? `「${item.title}」已重新整理入库，下载记录已清理`
            : `「${item.title}」已重新整理入库`,
        );
      } else if (res.task?.error_msg) {
        toast(res.task.error_msg);
      } else if (res.task_deleted) {
        toast(`「${item.title}」下载记录已清理`);
      } else {
        toast('已提交重新整理，请查看最新状态');
      }
      await load({ manual: true });
      onChanged?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
      await load({ manual: true });
    } finally {
      setRetryingId(0);
    }
  };

  const handleRepush = async (item: ChannelDownloadItem) => {
    if (item.task_id <= 0) return;
    setRepushingId(item.task_id);
    try {
      const res = await cinemaApi.repushTask(item.task_id);
      toast(res.ok ? `「${item.title}」已重新推送到下载器` : `「${item.title}」重新推送未成功`);
      await load({ manual: true });
      onChanged?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
      await load({ manual: true });
    } finally {
      setRepushingId(0);
    }
  };

  const handleBoostTrackers = async (item: ChannelDownloadItem) => {
    if (!item.torrent_hash) return;
    setBoostingHash(item.torrent_hash);
    try {
      const res = await cinemaApi.boostTorrentTrackers(item.torrent_hash);
      toast(res.message || `已注入 ${res.added} 条公共 TRACKER`);
      await load({ manual: true });
      onChanged?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setBoostingHash('');
    }
  };

  const handleRemoveOrphan = async (item: ChannelDownloadItem) => {
    const ok = await confirm({
      title: '移出任务',
      message: `确认将「${item.title}」从下载器中移出？仅移除种子任务，不删除已下载文件。`,
      confirmLabel: '确认移出',
      danger: true,
    });
    if (!ok) return;
    const key = `h${item.torrent_hash}`;
    setDeletingKey(key);
    try {
      await cinemaApi.deleteDownloaderTorrent({ hash: item.torrent_hash, delete_files: false });
      toast('已从下载器移出任务');
      await load({ manual: true });
      onChanged?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setDeletingKey('');
    }
  };

  const handleDeleteTaskItem = async (item: ChannelDownloadItem) => {
    const ok = await confirm({
      title: '删除下载任务记录',
      message: `确认删除「${item.title}」的任务记录？${
        item.in_downloader ? '同时会尝试从下载器移出对应种子（不删除已下载文件）。' : ''
      }已入库媒体文件不受影响。`,
      confirmLabel: '确认删除',
      danger: true,
    });
    if (!ok) return;
    const key = `t${item.task_id}`;
    setDeletingKey(key);
    try {
      await cinemaApi.deleteTask(item.task_id, { deleteTorrent: Boolean(item.in_downloader) });
      toast('任务记录已删除');
      await load({ manual: true });
      onChanged?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setDeletingKey('');
    }
  };

  const resetFilters = () => {
    setSearchQuery('');
    setFilter('');
  };

  const allItems = data?.items || EMPTY_ITEMS;
  const organizeLogs: OrganizeLog[] =
    (data as (ChannelDownloadsResponse & { organize_logs?: OrganizeLog[] }) | null)?.organize_logs ?? [];
  const visibleItems = useMemo(() => {
    if (filter === 'logs') return [];
    const qLower = searchQuery.trim().toLowerCase();
    return allItems.filter(item => {
      if (filter && itemCategory(item) !== filter) return false;
      if (qLower) {
        const hay = [
          item.title,
          item.torrent_name,
          item.torrent_hash,
          item.tags,
          item.dl_state_label,
          item.save_path,
          item.target_path,
          item.category,
          item.error_msg,
          item.dl_hint,
        ]
          .join(' ')
          .toLowerCase();
        if (!hay.includes(qLower)) return false;
      }
      return true;
    });
  }, [allItems, filter, searchQuery]);

  const visibleLogs = useMemo(() => {
    const qLower = searchQuery.trim().toLowerCase();
    return organizeLogs.filter(log => {
      if (!qLower) return true;
      return [log.src_path, log.dst_path, log.message, log.status, log.mode]
        .join(' ')
        .toLowerCase()
        .includes(qLower);
    });
  }, [organizeLogs, searchQuery]);

  const channelTag = (data?.channel_tag || `cmhub-ch-${mediaType}`).toUpperCase();
  const downloaderBadge = !data
    ? null
    : !data.downloader_configured
      ? {
          label: 'DOWNLOADER // 未配置',
          cls: 'border-[rgba(255,184,0,0.55)] bg-[rgba(255,184,0,0.16)] text-[#ffcc33]',
        }
      : !data.downloader_ok
        ? {
            label: 'DOWNLOADER // 离线',
            cls: 'border-[rgba(255,71,105,0.6)] bg-[rgba(255,71,105,0.18)] text-[#ff6b86]',
          }
        : {
            label: 'DOWNLOADER // 在线',
            cls: 'border-[rgba(0,255,162,0.55)] bg-[rgba(0,255,162,0.16)] text-[#00ffa2]',
          };

  const renderCard = (item: ChannelDownloadItem) => {
    const badge = resolveStateBadge(item);
    const isOrphan = Boolean(item.orphan_in_downloader || item.task_id === 0);
    const key = isOrphan && item.task_id <= 0 ? `h-${item.torrent_hash}` : `t-${item.task_id}-${item.torrent_hash}`;
    const pct = Math.max(0, Math.min(100, item.progress || 0));
    const showSxxExx =
      mediaType !== 'movie' && item.task_id > 0 && (item.season > 0 || item.episode > 0);
    const hintText = item.dl_hint || '';
    const errorText = item.error_msg || '';
    const canRetry = item.task_id > 0 && (item.status === 'failed' || item.status === 'manual');
    const canRepush =
      item.task_id > 0 &&
      (item.missing_in_downloader ||
        (!item.in_downloader && (item.status === 'failed' || item.status === 'downloading')));
    const dlStateLow = (item.dl_state || '').toLowerCase();
    const canBoostTrackers = Boolean(
      item.in_downloader &&
        item.torrent_hash &&
        ['metadl', 'forcedmetadl', 'stalleddl'].includes(dlStateLow),
    );
    const busyBoost = boostingHash === item.torrent_hash;
    const busyDelete = deletingKey === (item.task_id > 0 ? `t${item.task_id}` : `h${item.torrent_hash}`);
    const isErrHint = Boolean(item.dl_warning || item.status === 'failed');
    const hasTags = Boolean(item.tags && item.tags.trim());
    const cardTone = isErrHint || item.missing_in_downloader
      ? 'border-[var(--danger)]'
      : item.orphan_in_downloader || item.status === 'manual'
        ? 'border-[var(--warn)]'
        : 'border-[var(--border)] hover:border-[var(--border-strong)]';

    return (
      <div
        key={key}
        className={`ef-anim-fade transition-colors p-3 bg-[var(--surface-2)] border flex flex-col gap-2 min-w-0 ${cardTone}`}
      >
        <div className="flex items-start justify-between gap-2 flex-wrap">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 flex-wrap">
              <span className={`ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 border ${badge.cls}`}>
                {badge.label}
              </span>
              {item.orphan_in_downloader && (
                <span className="ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 border text-[var(--warn)] border-[var(--warn)]">
                  未关联种子
                </span>
              )}
              <span className="text-[13.5px] font-extrabold text-[var(--text)] break-words">
                {item.title || '—'}
              </span>
              {showSxxExx && (
                <span className="ef-mono text-[11px] text-[var(--text-2)]">
                  S{String(item.season).padStart(2, '0')}
                  {item.episode > 0 ? `E${String(item.episode).padStart(2, '0')}` : ''}
                </span>
              )}
            </div>
            <div className="ef-mono text-[11px] text-[var(--text-3)] mt-1 break-all">
              {item.torrent_name || item.torrent_hash || '—'}
            </div>
            {item.torrent_hash && (
              <div className="ef-mono text-[10px] text-[var(--text-3)] mt-0.5 break-all">
                HASH // {item.torrent_hash}
              </div>
            )}
          </div>
          <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
            {canBoostTrackers && (
              <Button
                size="sm"
                variant="outline"
                disabled={busyBoost}
                onClick={() => void handleBoostTrackers(item)}
              >
                {busyBoost ? '注入中...' : '↻ 注入 TRACKER'}
              </Button>
            )}
            {canRetry && (
              <Button
                size="sm"
                variant="outline"
                disabled={retryingId === item.task_id}
                onClick={() => void handleRetry(item)}
              >
                {retryingId === item.task_id ? '整理中...' : '↻ 重试整理'}
              </Button>
            )}
            {canRepush && (
              <Button
                size="sm"
                variant="outline"
                disabled={repushingId === item.task_id}
                onClick={() => void handleRepush(item)}
              >
                {repushingId === item.task_id ? '推送中...' : '↻ 重新推送'}
              </Button>
            )}
            {isOrphan && item.task_id <= 0 ? (
              <Button
                size="sm"
                variant="danger"
                disabled={busyDelete}
                onClick={() => void handleRemoveOrphan(item)}
              >
                {busyDelete ? '处理中...' : '移出任务'}
              </Button>
            ) : (
              <Button
                size="sm"
                variant="danger"
                disabled={busyDelete}
                onClick={() => void handleDeleteTaskItem(item)}
              >
                {busyDelete ? '处理中...' : '删除'}
              </Button>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex-1 h-[6px] bg-[var(--surface-3)] overflow-hidden">
            <div
              className="h-full bg-[var(--accent-ui)] transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
          <span className="ef-mono text-[11px] font-bold text-[var(--text-2)] tabular-nums shrink-0 w-[52px] text-right">
            {pct.toFixed(1)}%
          </span>
        </div>

        <div className="flex items-center gap-x-3 gap-y-1 flex-wrap ef-mono text-[10.5px] text-[var(--text-2)] tabular-nums">
          <span>DL {item.in_downloader ? fmtSpeed(item.dlspeed) : '—'}</span>
          <span>UP {item.in_downloader ? fmtSpeed(item.upspeed) : '—'}</span>
          <span>SIZE {fmtSize(item.size_bytes)}</span>
          <span>
            S / L {item.in_downloader ? `${item.num_seeds} / ${item.num_leechs}` : '—'}
          </span>
          <span>ETA {item.in_downloader ? fmtEta(item.eta) : '—'}</span>
        </div>

        {(hintText || errorText) && (
          <div
            className={`ef-mono text-[11px] leading-relaxed px-2.5 py-1.5 border break-words flex flex-col gap-1 ${
              isErrHint
                ? 'border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]'
                : 'border-[var(--warn)] bg-[var(--warn-bg)] text-[var(--warn)]'
            }`}
          >
            {hintText && <div>{hintText}</div>}
            {errorText && <div>{errorText}</div>}
          </div>
        )}

        {(hasTags || item.save_path || item.target_path) && (
          <div className="flex flex-col gap-1 min-w-0">
            {hasTags && (
              <div className="ef-mono text-[10.5px] text-[var(--text-3)] break-all">
                TAGS // {item.tags}
              </div>
            )}
            {item.save_path && (
              <div className="ef-mono text-[10.5px] text-[var(--text-2)] break-all">
                SAVE // {item.save_path}
              </div>
            )}
            {item.target_path && (
              <div className="ef-mono text-[10.5px] text-[var(--ok)] break-all">
                TARGET // {item.target_path}
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const renderLog = (log: OrganizeLog) => {
    const isOk = log.status.trim().toLowerCase() === 'ok';
    const statusLabel = isOk ? 'OK' : 'ERROR';
    const modeLabel = (log.mode || '').trim().toUpperCase() || '—';
    return (
      <div
        key={log.id}
        className={`ef-anim-fade p-3 bg-[var(--surface-2)] border flex flex-col gap-2 min-w-0 ${
          isOk ? 'border-[var(--border)]' : 'border-[var(--danger)]'
        }`}
      >
        <div className="flex items-start justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-2 flex-wrap min-w-0">
            <span
              className={`ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 border ${
                isOk
                  ? 'text-[var(--ok)] border-[var(--ok)]'
                  : 'text-[var(--danger)] border-[var(--danger)]'
              }`}
            >
              {statusLabel}
            </span>
            <span className="ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--text-2)]">
              {modeLabel}
            </span>
            <span
              className={`text-[13px] font-bold break-words ${
                isOk ? 'text-[var(--text)]' : 'text-[var(--danger)]'
              }`}
            >
              {log.message || '—'}
            </span>
          </div>
          <span className="ef-mono text-[10.5px] text-[var(--text-3)] tabular-nums shrink-0">
            {fmtDateTime(log.created_at)}
          </span>
        </div>
        <div className="ef-mono text-[11px] break-all flex flex-col gap-1 min-w-0">
          <div className="text-[var(--text-2)]">
            <span className="font-bold text-[var(--text-3)]">SRC</span> // {log.src_path || '—'}
          </div>
          <div className="text-[var(--text-2)]">
            <span className="font-bold text-[var(--ok)]">DST</span> // {log.dst_path || '—'}
          </div>
        </div>
      </div>
    );
  };

  return (
    <Panel
      className="cm-panel"
      idx="01"
      title={
        <span className="inline-flex items-center gap-1.5 flex-wrap align-middle whitespace-normal">
          <span className="whitespace-nowrap">DOWNLOADS // 正在下载</span>
          <span className="ef-mono text-[10.5px] font-bold px-1.5 py-0.5 border whitespace-nowrap border-white/25 bg-white/10 text-white/90">
            CHANNEL TAG: {channelTag}
          </span>
          {data && (
            <span className="ef-mono text-[10.5px] font-bold px-1.5 py-0.5 border whitespace-nowrap border-white/20 bg-white/8 text-white/85">
              入库清理任务：{data.auto_delete_completed ? '已开启' : '已关闭（做种模式）'}
            </span>
          )}
          {data && (
            <span className="ef-mono text-[10.5px] font-bold px-1.5 py-0.5 border whitespace-nowrap border-white/20 bg-white/8 text-white/85">
              入库清理记录：{data.auto_delete_organized_task ? '已开启' : '已关闭'}
            </span>
          )}
          {data && downloaderBadge && (
            <span
              title={!data.downloader_configured || data.downloader_ok ? undefined : data.downloader_error || undefined}
              className={`ef-mono text-[10.5px] font-bold px-1.5 py-0.5 border whitespace-nowrap ${downloaderBadge.cls}`}
            >
              {downloaderBadge.label}
            </span>
          )}
        </span>
      }
      headRight={
        <div className="flex items-center gap-1.5 flex-wrap">
          <Button size="sm" variant="topbar" disabled={syncing} onClick={() => void handleSync()}>
            {syncing ? '同步中...' : '↻ 同步并整理'}
          </Button>
          <Button size="sm" variant="topbar" disabled={refreshing} onClick={() => void load({ manual: true })}>
            {refreshing ? '刷新中...' : '↻ 刷新列表'}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-3.5">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <SearchBar
            value={searchQuery}
            onChange={setSearchQuery}
            placeholder={filter === 'logs' ? '搜索入库路径、状态或模式' : '搜索任务标题、种子名或标签'}
            clearLabel="清空下载搜索"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border)]">
          <OptionGroup
            size="sm"
            options={FILTER_OPTIONS}
            value={filter}
            onChange={v => setFilter(v as FilterKey)}
          />
          <Button
            size="sm"
            variant="outline"
            className="ml-auto shrink-0 h-[32px] !px-2.5 text-[12px]"
            onClick={resetFilters}
          >
            重置筛选
          </Button>
        </div>

        {loadErr && <div className="ef-telemetry err">下载任务状态读取失败：{loadErr}</div>}

        {loading && !data ? (
          <div className="min-h-[360px] grid place-items-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">
            正在读取下载任务与下载器遥测...
          </div>
        ) : !data && loadErr ? (
          <div className="min-h-[220px] py-10 px-4 text-center flex flex-col items-center justify-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
            <Button size="sm" variant="outline" onClick={() => void load({ manual: true })}>
              ↻ 重试
            </Button>
          </div>
        ) : filter === 'logs' ? (
          visibleLogs.length === 0 ? (
            <div className="min-h-[220px] py-10 px-4 text-center flex items-center justify-center border border-[var(--border)] bg-[var(--surface-2)]">
              <div className="text-[13px] text-[var(--text-3)]">暂无整理入库记录</div>
            </div>
          ) : (
            <div className="flex flex-col gap-2.5">{visibleLogs.map(renderLog)}</div>
          )
        ) : visibleItems.length === 0 ? (
          <div className="min-h-[220px] py-10 px-4 text-center flex items-center justify-center border border-[var(--border)] bg-[var(--surface-2)]">
            <div className="text-[13px] text-[var(--text-3)]">
              {allItems.length > 0 ? '当前筛选条件下暂无下载任务。' : '当前频道暂无下载任务与入库历史。'}
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">{visibleItems.map(renderCard)}</div>
        )}
      </div>
    </Panel>
  );
}
