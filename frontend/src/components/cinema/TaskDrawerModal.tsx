import { useCallback, useEffect, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type { DownloadTask, MediaType } from '../../api/types';
import { Button, Modal, useDialog, useToast } from '../endfield';

interface TaskDrawerModalProps {
  open: boolean;
  mediaType: MediaType;
  onClose: () => void;
  onChanged: () => void;
}

const STATUS_META: Record<string, { label: string; cls: string }> = {
  queued: { label: '排队中', cls: 'text-[var(--text-2)] border-[var(--border-strong)]' },
  downloading: { label: '下载中', cls: 'text-[var(--accent-tag-fg)] border-[var(--accent-ui)]' },
  organizing: { label: '整理中', cls: 'text-[var(--accent-tag-fg)] border-[var(--accent-ui)]' },
  organized: { label: '已入库', cls: 'text-[var(--ok)] border-[var(--ok)]' },
  manual: { label: '待核对', cls: 'text-[var(--warn)] border-[var(--warn)]' },
  failed: { label: '整理失败', cls: 'text-[var(--danger)] border-[var(--danger)]' },
};

export function TaskDrawerModal({ open, mediaType, onClose, onChanged }: TaskDrawerModalProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [tasks, setTasks] = useState<DownloadTask[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [retryingId, setRetryingId] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await cinemaApi.listTasks(mediaType);
      setTasks(res.tasks);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [mediaType, toast]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const handleSync = async () => {
    setSyncing(true);
    try {
      const res = await cinemaApi.syncTasks();
      toast(`已同步 ${res.checked} 项进行中任务，完成入库 ${res.organized} 项`);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSyncing(false);
    }
  };

  const handleRetryOrganize = async (task: DownloadTask) => {
    setRetryingId(task.id);
    try {
      await cinemaApi.organizeTask(task.id);
      toast(`「${task.title}」已重新整理入库`);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
      await load();
    } finally {
      setRetryingId(0);
    }
  };

  const handleDelete = async (task: DownloadTask) => {
    const ok = await confirm({
      title: '删除任务记录',
      message: `确认移除「${task.title}」的后台任务记录？已入库媒体文件不受影响。`,
      confirmLabel: '确认删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await cinemaApi.deleteTask(task.id);
      toast('任务记录已删除');
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="TASKS // 后台下载任务"
      kicker="BACKGROUND DISPATCH & ERROR RECOVERY"
      size="lg"
      footer={
        <div className="w-full flex items-center justify-between gap-2 flex-wrap">
          <span className="ef-mono text-[11px] text-[var(--text-3)]">
            下载完成后后台自动移库并清理下载器任务，异常项可在此查看报错并重试。
          </span>
          <div className="flex items-center gap-2">
            <Button size="md" variant="outline" disabled={syncing} onClick={() => void handleSync()}>
              {syncing ? '同步中...' : '↻ 同步状态'}
            </Button>
            <Button size="md" variant="accent" onClick={onClose}>
              关闭
            </Button>
          </div>
        </div>
      }
    >
      <div className="flex flex-col gap-2.5 max-h-[460px] overflow-y-auto pr-1">
        {loading && tasks.length === 0 ? (
          <div className="py-10 text-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">正在读取后台任务记录...</div>
        ) : tasks.length === 0 ? (
          <div className="py-10 text-center text-[13px] text-[var(--text-3)] bg-[var(--surface-2)] border border-[var(--border)]">
            当前频道暂无后台下载与整理记录。
          </div>
        ) : (
          tasks.map(task => {
            const meta = STATUS_META[task.status] || STATUS_META.queued;
            const canRetry = task.status === 'failed' || task.status === 'manual';
            return (
              <div
                key={`${task.id}-${task.status}`}
                className="ef-anim-fade transition-colors p-3 bg-[var(--surface-2)] border border-[var(--border)] hover:border-[var(--border-strong)] flex flex-col gap-2"
              >
                <div className="flex items-start justify-between gap-2 flex-wrap">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className={`ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 border ${meta.cls}`}>
                        {meta.label}
                      </span>
                      <span className="text-[13.5px] font-extrabold text-[var(--text)] break-words">
                        {task.title}
                      </span>
                      {task.media_type !== 'movie' && (
                        <span className="ef-mono text-[11px] text-[var(--text-2)]">
                          S{String(task.season).padStart(2, '0')}
                          {task.episode > 0 ? `E${String(task.episode).padStart(2, '0')}` : ''}
                        </span>
                      )}
                    </div>
                    <div className="ef-mono text-[11px] text-[var(--text-3)] mt-1 break-all">
                      {task.torrent_name}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {canRetry && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={retryingId === task.id}
                        onClick={() => void handleRetryOrganize(task)}
                      >
                        {retryingId === task.id ? '整理中...' : '↻ 重试整理'}
                      </Button>
                    )}
                    <Button size="sm" variant="danger" onClick={() => void handleDelete(task)}>
                      删除
                    </Button>
                  </div>
                </div>

                {task.status === 'downloading' && (
                  <div className="flex items-center gap-2">
                    <div className="flex-1 h-1.5 bg-[var(--surface-3)] overflow-hidden">
                      <div
                        className="h-full bg-[var(--accent-ui)] transition-all"
                        style={{ width: `${Math.min(100, Math.max(0, task.progress))}%` }}
                      />
                    </div>
                    <span className="ef-mono text-[11px] text-[var(--text-2)] tabular-nums">
                      {task.progress.toFixed(1)}%
                    </span>
                  </div>
                )}

                {task.target_path && (
                  <div className="ef-mono text-[11px] text-[var(--ok)] break-all">
                    → {task.target_path}
                  </div>
                )}

                {task.error_msg && (
                  <div className="ef-mono text-[11px] text-[var(--danger)] break-all">
                    {task.error_msg}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </Modal>
  );
}
