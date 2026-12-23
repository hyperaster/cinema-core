import { useCallback, useEffect, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type { DownloadTask, MediaType, OrganizeLog } from '../../api/types';
import { Button, Panel, useDialog, useToast } from '../endfield';

interface TaskPanelProps {
  mediaType: MediaType;
  refreshSignal: number;
  onChanged: () => void;
}

const STATUS_META: Record<string, { label: string; cls: string }> = {
  queued: { label: '排队中', cls: 'text-[var(--text-2)] border-[var(--border)]' },
  downloading: { label: '下载中', cls: 'text-[var(--accent-ui)] border-[var(--accent-ui)]' },
  organizing: { label: '整理中', cls: 'text-[var(--accent-ui)] border-[var(--accent-ui)]' },
  organized: { label: '已入库', cls: 'text-[var(--ok)] border-[var(--ok)]' },
  manual: { label: '待核对', cls: 'text-[var(--warn)] border-[var(--warn)]' },
  failed: { label: '失败', cls: 'text-[var(--danger)] border-[var(--danger)]' },
};

function fmtTime(ts: number): string {
  if (!ts) return '-';
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function TaskPanel({ mediaType, refreshSignal, onChanged }: TaskPanelProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();
  const [tasks, setTasks] = useState<DownloadTask[]>([]);
  const [logs, setLogs] = useState<OrganizeLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [busyId, setBusyId] = useState<number>(0);

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.listTasks(mediaType);
      setTasks(res.tasks);
      setLogs(res.logs);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [mediaType, toast]);

  useEffect(() => {
    void load();
  }, [load, refreshSignal]);

  useEffect(() => {
    const hasActive = tasks.some(t => t.status === 'downloading' || t.status === 'organizing');
    const id = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load();
    }, hasActive ? 4000 : 20000);
    return () => window.clearInterval(id);
  }, [tasks, load]);

  const handleSync = async () => {
    setSyncing(true);
    try {
      const res = await cinemaApi.syncTasks();
      toast(`已同步 ${res.checked} 个活动任务，自动整理 ${res.organized} 项`);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSyncing(false);
    }
  };

  const handleOrganize = async (task: DownloadTask) => {
    setBusyId(task.id);
    try {
      await cinemaApi.organizeTask(task.id);
      toast(`「${task.title}」整理完成`);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(0);
    }
  };

  const handleDelete = async (task: DownloadTask) => {
    const ok = await confirm({
      title: '删除下载整理记录',
      message: `确认从任务列表中移除「${task.title}」？此操作不会删除已入库媒体文件。`,
      confirmLabel: '确认删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await cinemaApi.deleteTask(task.id);
      toast('记录已移除');
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <Panel
        idx="01"
        title="DISPATCH // 绑定下载与整理队列"
        tag={`${tasks.length} ITEMS`}
        headRight={
          <Button size="sm" variant="topbar" disabled={syncing} onClick={() => void handleSync()}>
            {syncing ? '同步中...' : '↻ 同步进度并整理'}
          </Button>
        }
      >
        {loading ? (
          <div className="p-6 text-center ef-mono text-[12px] text-[var(--text-3)]">正在读取任务队列...</div>
        ) : tasks.length === 0 ? (
          <div className="p-8 text-center text-[13px] text-[var(--text-3)]">
            当前频道尚无下载整理任务，请前往「分类发现」检索资源并一键推送。
          </div>
        ) : (
          <div className="divide-y divide-[var(--border)]">
            {tasks.map(t => {
              const sm = STATUS_META[t.status] || STATUS_META.queued;
              return (
                <div key={t.id} className="p-3.5 flex flex-col gap-2 bg-[var(--surface)]">
                  <div className="flex items-start justify-between gap-3 flex-wrap">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className={`ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 border ${sm.cls}`}>
                          {sm.label}
                        </span>
                        {t.anime_kind && (
                          <span className="ef-mono text-[10.5px] font-bold px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text-2)] uppercase">
                            {t.anime_kind}
                          </span>
                        )}
                        <span className="text-[14px] font-extrabold text-[var(--text)] break-words">
                          {t.title} {t.year ? `(${t.year})` : ''}
                        </span>
                        <span className="ef-mono text-[11px] text-[var(--text-3)]">
                          {t.organize_mode.toUpperCase()}
                        </span>
                      </div>
                      <div className="mt-1 ef-mono text-[11px] text-[var(--text-3)] break-all">
                        {t.torrent_name}
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busyId === t.id}
                        onClick={() => void handleOrganize(t)}
                      >
                        {busyId === t.id ? '整理中...' : '▶ 立即整理'}
                      </Button>
                      <Button size="sm" variant="danger" onClick={() => void handleDelete(t)}>
                        删除
                      </Button>
                    </div>
                  </div>

                  {t.status === 'downloading' && (
                    <div className="flex items-center gap-3">
                      <div className="flex-1 h-1.5 bg-[var(--surface-3)] overflow-hidden">
                        <div
                          className="h-full bg-[var(--accent-ui)] transition-all"
                          style={{ width: `${Math.min(100, Math.max(0, t.progress))}%` }}
                        />
                      </div>
                      <span className="ef-mono text-[11px] font-bold text-[var(--text-2)] tabular-nums">
                        {t.progress.toFixed(1)}%
                      </span>
                    </div>
                  )}

                  {t.target_path && (
                    <div className="ef-mono text-[11px] text-[var(--ok)] break-all">
                      TARGET: {t.target_path}
                    </div>
                  )}
                  {t.error_msg && (
                    <div className="ef-mono text-[11px] text-[var(--danger)] break-all">
                      ERROR: {t.error_msg}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Panel>

      {logs.length > 0 && (
        <Panel idx="02" title="HISTORY // 最近入库整理台账" tag={`${logs.length} RECORDS`}>
          <div className="divide-y divide-[var(--border)] max-h-[300px] overflow-y-auto">
            {logs.map(lg => (
              <div key={lg.id} className="px-3.5 py-2.5 flex flex-col gap-1 text-[12px]">
                <div className="flex items-center justify-between gap-2 flex-wrap ef-mono text-[11px]">
                  <span className={lg.status === 'ok' ? 'text-[var(--ok)] font-bold' : 'text-[var(--danger)] font-bold'}>
                    [{lg.mode.toUpperCase()}] {lg.message || lg.status.toUpperCase()}
                  </span>
                  <span className="text-[var(--text-3)]">{fmtTime(lg.created_at)}</span>
                </div>
                <div className="ef-mono text-[11px] text-[var(--text-2)] break-all">{lg.dst_path || lg.src_path}</div>
              </div>
            ))}
          </div>
        </Panel>
      )}
    </div>
  );
}
