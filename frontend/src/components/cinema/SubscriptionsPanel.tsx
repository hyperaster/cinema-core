import { useCallback, useEffect, useState } from 'react';
import { cinemaApi, posterProxyUrl } from '../../api/client';
import type { MediaType, SubscriptionItem } from '../../api/types';
import { Button, OptionGroup, Panel, Switch, useDialog, useToast } from '../endfield';
import { SubscriptionModal } from './SubscriptionModal';

interface SubscriptionsPanelProps {
  mediaType: MediaType;
  refreshSignal: number;
  onChanged: () => void;
  onQuickSearch: (sub: SubscriptionItem) => void;
}

const STATUS_FILTERS = [
  { value: '', label: '全部' },
  { value: 'ongoing', label: '追踪中' },
  { value: 'completed', label: '已完结' },
  { value: 'paused', label: '已暂停' },
  { value: 'stalled', label: '疑似停更' },
];

const KIND_FILTERS = [
  { value: '', label: '全部类型' },
  { value: 'tv', label: 'TV' },
  { value: 'movie', label: '剧场版' },
  { value: 'ova', label: 'OVA' },
];

const KIND_TEXT: Record<string, string> = {
  tv: 'TV',
  movie: '剧场版',
  ova: 'OVA',
};

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  ongoing: { label: '追踪中', cls: 'text-[var(--ok)] border-[var(--ok)]' },
  completed: { label: '已完结', cls: 'text-[var(--text-2)] border-[var(--border-strong)]' },
  paused: { label: '已暂停', cls: 'text-[var(--text-3)] border-[var(--border)]' },
};

export function SubscriptionsPanel({
  mediaType,
  refreshSignal,
  onChanged,
  onQuickSearch,
}: SubscriptionsPanelProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [allItems, setAllItems] = useState<SubscriptionItem[]>([]);
  const [stalledDays, setStalledDays] = useState(14);
  const [statusFilter, setStatusFilter] = useState('');
  const [kindFilter, setKindFilter] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [checkingAll, setCheckingAll] = useState(false);
  const [syncingLib, setSyncingLib] = useState(false);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<SubscriptionItem | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.listSubscriptions({ media_type: mediaType, include_library: true });
      setAllItems(res.items);
      setStalledDays(res.stalled_days);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [mediaType, toast]);

  useEffect(() => {
    void load();
  }, [load, refreshSignal]);

  const qLower = searchQuery.trim().toLowerCase();
  const filtered = allItems.filter(it => {
    if (kindFilter && it.anime_kind !== kindFilter) return false;
    if (statusFilter === 'stalled' && !it.is_stalled) return false;
    if (statusFilter && statusFilter !== 'stalled' && it.status !== statusFilter) return false;
    if (qLower) {
      const hay = `${it.title || ''} ${it.original_title || ''} ${it.subgroup || ''}`.toLowerCase();
      if (!hay.includes(qLower)) return false;
    }
    return true;
  });

  const stalledCount = allItems.filter(i => i.is_stalled).length;

  const handleToggleEnabled = async (sub: SubscriptionItem, next: boolean) => {
    try {
      await cinemaApi.updateSubscription(sub.id, {
        enabled: next,
        status: next && sub.status === 'paused' ? 'ongoing' : sub.status,
      });
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSyncLibrary = async () => {
    setSyncingLib(true);
    try {
      const res = await cinemaApi.syncLibrarySubscriptions(mediaType);
      if (!res.media_server_configured) {
        toast(`已补全 ${res.resolved_totals} 条总集数（尚未在系统设置中配置 EMBY / JELLYFIN）`);
      } else {
        toast(`已核查 ${res.checked} 项订阅：库内已收录 ${res.in_library} 项，同步进度 ${res.updated} 项`);
      }
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSyncingLib(false);
    }
  };

  const handleCheckAll = async () => {
    setCheckingAll(true);
    try {
      const res = await cinemaApi.checkAllSubscriptions(mediaType);
      toast(`巡检 ${res.checked} 项活跃订阅，推送 ${res.dispatched} 个新资源`);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setCheckingAll(false);
    }
  };

  const handleDelete = async (sub: SubscriptionItem) => {
    const ok = await confirm({
      title: '删除订阅',
      message: `确认删除「${sub.title}」的订阅记录？已入库的本地媒体文件不受影响。`,
      confirmLabel: '确认删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await cinemaApi.deleteSubscription(sub.id);
      toast('订阅已删除');
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const activeFilters =
    mediaType === 'movie'
      ? STATUS_FILTERS.filter(f => f.value !== 'stalled')
      : STATUS_FILTERS;

  return (
    <div className="flex flex-col gap-4">
      <Panel
        className="cm-panel"
        idx="01"
        title="WATCHLIST // 我的订阅与库内状态"
        tag={stalledCount > 0 && mediaType !== 'movie' ? `疑似停更 ${stalledCount}` : `${allItems.length} SUBS`}
        tagTone={stalledCount > 0 && mediaType !== 'movie' ? 'warn' : ''}
        headRight={
          <div className="flex items-center gap-1.5 flex-wrap">
            <Button size="sm" variant="topbar" disabled={syncingLib} onClick={() => void handleSyncLibrary()}>
              {syncingLib ? '同步中...' : '↻ 同步库进度'}
            </Button>
            <Button size="sm" variant="topbar" disabled={checkingAll} onClick={() => void handleCheckAll()}>
              {checkingAll ? '检查中...' : '↻ 检查更新'}
            </Button>
          </div>
        }
      >
        <div className="flex flex-col gap-3.5">
          {/* Filters + Search */}
          <div className="flex items-center justify-between gap-2.5 flex-wrap">
            <div className="flex items-center gap-2 flex-wrap">
              <OptionGroup
                options={activeFilters.map(f => ({
                  value: f.value,
                  label: f.value === 'stalled' && stalledCount > 0 ? `${f.label} (${stalledCount})` : f.label,
                }))}
                value={statusFilter}
                onChange={setStatusFilter}
              />
              {mediaType === 'anime' && (
                <OptionGroup options={KIND_FILTERS} value={kindFilter} onChange={setKindFilter} />
              )}
            </div>
            <div className="flex items-center gap-1.5 px-2.5 bg-[var(--surface-2)] border border-[var(--border-strong)] focus-within:border-[var(--accent-ui)] min-w-[200px] sm:w-[240px]">
              <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)] shrink-0">FIND &gt;</span>
              <input
                type="text"
                value={searchQuery}
                onChange={e => setSearchQuery(e.target.value)}
                placeholder="搜索片名或字幕组"
                className="flex-1 min-w-0 border-0 bg-transparent text-[var(--text)] py-1 text-[12px] outline-none"
              />
              {searchQuery && (
                <button
                  type="button"
                  aria-label="清空订阅搜索"
                  onClick={() => setSearchQuery('')}
                  className="border-0 bg-transparent text-[var(--text-3)] hover:text-[var(--text)] text-[11px] font-bold px-0.5 cursor-pointer shrink-0"
                >
                  ✕
                </button>
              )}
            </div>
          </div>

          {loading ? (
            <div className="py-12 text-center ef-mono text-[12px] text-[var(--text-3)]">正在加载订阅列表与媒体库状态...</div>
          ) : allItems.length === 0 ? (
            <div className="py-12 px-4 text-center flex flex-col items-center gap-3 bg-[var(--surface-2)] border border-[var(--border)]">
              <div className="text-[14px] font-extrabold text-[var(--text)]">尚无订阅记录</div>
              <p className="m-0 max-w-[500px] text-[12.5px] text-[var(--text-2)]">
                {mediaType === 'movie'
                  ? '可前往「分类发现」点选任意已上映但暂无资源的电影，点击「+ 订阅出源」自动监控高清资源并发送通知。'
                  : '可前往「分类发现」点选任意作品检索资源，并在对应字幕组右侧开启订阅。'}
              </p>
            </div>
          ) : filtered.length === 0 ? (
            <div className="py-10 text-center bg-[var(--surface-2)] border border-[var(--border)]">
              <div className="text-[13px] text-[var(--text-3)]">当前状态下暂无订阅记录。</div>
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
              {filtered.map(sub => {
                const stMeta = STATUS_BADGE[sub.status] || STATUS_BADGE.ongoing;
                const lib = sub.library_status;
                const displayCur = Math.max(sub.current_episode, lib?.episode_count ?? 0);
                const pct =
                  sub.total_episodes > 0
                    ? Math.min(100, Math.round((displayCur / sub.total_episodes) * 100))
                    : 0;
                return (
                  <div
                    key={sub.id}
                    className={`ef-chamfer-card p-3 bg-[var(--surface-2)] border flex gap-3 min-w-0 ${
                      sub.is_stalled && mediaType !== 'movie' ? 'border-[var(--warn)]' : 'border-[var(--border)]'
                    }`}
                  >
                    <div className="w-[74px] shrink-0 aspect-[2/3] bg-[var(--surface-3)] border border-[var(--border)] overflow-hidden self-start">
                      {sub.poster_url ? (
                        <img
                          src={posterProxyUrl(sub.poster_url, true)}
                          alt={sub.title}
                          loading="lazy"
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <div className="w-full h-full grid place-items-center ef-mono text-[10px] text-[var(--text-3)]">
                          {mediaType === 'movie' ? sub.year || 'FILM' : `S${String(sub.season).padStart(2, '0')}`}
                        </div>
                      )}
                    </div>

                    <div className="flex-1 min-w-0 flex flex-col gap-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="text-[14px] font-extrabold text-[var(--text)] truncate">
                            {sub.title}
                          </div>
                          {sub.original_title && sub.original_title !== sub.title && (
                            <div className="text-[11.5px] text-[var(--text-3)] truncate">{sub.original_title}</div>
                          )}
                        </div>
                        <Switch checked={sub.enabled} onCheckedChange={v => void handleToggleEnabled(sub, v)} />
                      </div>

                      <div className="flex items-center gap-1.5 flex-wrap ef-mono text-[10.5px]">
                        <span className={`px-1.5 py-0.5 border font-bold ${stMeta.cls}`}>{stMeta.label}</span>
                        {lib?.configured && lib.summary && (
                          <span
                            className={`px-1.5 py-0.5 border font-bold ${
                              lib.complete || lib.caught_up
                                ? 'bg-[var(--ok-bg)] text-[var(--ok)] border-[var(--ok)]/50'
                                : lib.in_library
                                  ? 'bg-[var(--warn-bg)] text-[var(--warn)] border-[var(--warn)]/50'
                                  : 'bg-[var(--surface)] text-[var(--text-3)] border-[var(--border)]'
                            }`}
                          >
                            {lib.summary}
                          </span>
                        )}
                        {sub.is_stalled && mediaType !== 'movie' && (
                          <span className="px-1.5 py-0.5 bg-[var(--warn)] text-[#181a1f] font-extrabold">
                            疑似停更 {sub.days_since_update} 天 (阈值 {stalledDays}D)
                          </span>
                        )}
                        {sub.anime_kind && KIND_TEXT[sub.anime_kind] && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text)] font-bold">
                            {KIND_TEXT[sub.anime_kind]}
                          </span>
                        )}
                        {mediaType !== 'movie' && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                            S{String(sub.season).padStart(2, '0')}
                          </span>
                        )}
                        {sub.subgroup && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                            {sub.subgroup}
                          </span>
                        )}
                        {sub.rss_url && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--accent-ui)] border border-[var(--border)]">
                            RSS
                          </span>
                        )}
                      </div>

                      {mediaType !== 'movie' && (
                        <div className="flex items-center gap-2">
                          <div className="flex-1 h-1.5 bg-[var(--surface-3)] overflow-hidden">
                            <div className="h-full bg-[var(--ok)] transition-all" style={{ width: `${pct}%` }} />
                          </div>
                          <span className="ef-mono text-[11px] font-bold text-[var(--text-2)] tabular-nums shrink-0">
                            {sub.total_episodes > 0 ? `${displayCur} / ${sub.total_episodes} 集` : `已收 ${displayCur} 集`}
                          </span>
                        </div>
                      )}

                      <div className="flex items-center gap-1.5 flex-wrap pt-1">
                        <Button size="sm" variant="accent" onClick={() => onQuickSearch(sub)}>
                          ▶ 搜资源
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setEditing(sub);
                            setModalOpen(true);
                          }}
                        >
                          编辑
                        </Button>
                        <Button size="sm" variant="danger" onClick={() => void handleDelete(sub)}>
                          删除
                        </Button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </Panel>

      <SubscriptionModal
        open={modalOpen}
        mediaType={mediaType}
        editing={editing}
        onClose={() => setModalOpen(false)}
        onSaved={() => {
          void load();
          onChanged();
        }}
      />
    </div>
  );
}
