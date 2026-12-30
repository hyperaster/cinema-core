import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi, posterProxyUrl } from '../../api/client';
import type { CardDensity, MediaType, SubscriptionItem } from '../../api/types';
import { Button, OptionGroup, Panel, SearchBar, Switch, useDialog, useToast } from '../endfield';
import { SubscriptionModal } from './SubscriptionModal';

interface SubscriptionsPanelProps {
  mediaType: MediaType;
  cardDensity: CardDensity;
  refreshSignal: number;
  initialSubs?: SubscriptionItem[];
  onChanged: () => void;
  onQuickSearch: (sub: SubscriptionItem) => void;
}

const STATUS_FILTERS = [
  { value: '', label: '全部' },
  { value: 'ongoing', label: '订阅中' },
  { value: 'completed', label: '已完结' },
  { value: 'stalled', label: '已停更' },
];

const KIND_TEXT: Record<string, string> = {
  tv: 'TV',
  movie: '剧场版',
  ova: 'OVA',
};

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  ongoing: { label: '订阅中', cls: 'text-[var(--ok)] border-[var(--ok)]' },
  completed: { label: '已完结', cls: 'text-[var(--text-2)] border-[var(--border-strong)]' },
  paused: { label: '已停更', cls: 'text-[var(--text-3)] border-[var(--border)]' },
};

function isSubStalledOrPaused(sub: SubscriptionItem): boolean {
  return Boolean(sub.is_stalled || sub.status === 'paused' || (!sub.enabled && sub.status !== 'completed'));
}

function isMovieReady(sub: SubscriptionItem): boolean {
  return Boolean(
    sub.status === 'completed' ||
      sub.current_episode >= 1 ||
      sub.library_status?.in_library ||
      sub.library_status?.complete,
  );
}

export function SubscriptionsPanel({
  mediaType,
  cardDensity,
  refreshSignal,
  initialSubs = [],
  onChanged,
  onQuickSearch,
}: SubscriptionsPanelProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [allItems, setAllItems] = useState<SubscriptionItem[]>(initialSubs);
  const [posterErrors, setPosterErrors] = useState<Set<string>>(new Set());
  const [stalledDays, setStalledDays] = useState(14);
  const [statusFilter, setStatusFilter] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [loading, setLoading] = useState(initialSubs.length === 0);
  const [checkingAll, setCheckingAll] = useState(false);
  const [syncingLib, setSyncingLib] = useState(false);
  const [syncWarning, setSyncWarning] = useState('');
  const [loadError, setLoadError] = useState('');
  const hasLibLoadedRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const reqSeqRef = useRef(0);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<SubscriptionItem | null>(null);

  const load = useCallback(async () => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const seq = ++reqSeqRef.current;
    try {
      const res = await cinemaApi.listSubscriptions(
        { media_type: mediaType, include_library: true },
        { signal: ctrl.signal },
      );
      if (seq !== reqSeqRef.current) return;
      hasLibLoadedRef.current = true;
      setAllItems(res.items);
      setStalledDays(res.stalled_days);
      setSyncWarning('');
      setLoadError('');
    } catch (e) {
      if (
        ctrl.signal.aborted ||
        (e instanceof Error && e.name === 'AbortError') ||
        seq !== reqSeqRef.current
      ) {
        return;
      }
      setSyncWarning(e instanceof Error ? e.message : String(e));
      const primaryError = e instanceof Error ? e.message : String(e);
      try {
        const fast = await cinemaApi.listSubscriptions(
          { media_type: mediaType },
          { signal: ctrl.signal },
        );
        if (seq === reqSeqRef.current) {
          setAllItems(fast.items);
          setStalledDays(fast.stalled_days);
          setLoadError('');
        }
      } catch (fastErr) {
        if (
          ctrl.signal.aborted ||
          (fastErr instanceof Error && fastErr.name === 'AbortError') ||
          seq !== reqSeqRef.current
        ) {
          return;
        }
        const fastMessage = fastErr instanceof Error ? fastErr.message : String(fastErr || '');
        setLoadError(fastMessage || primaryError);
      }
    } finally {
      if (seq === reqSeqRef.current) setLoading(false);
    }
  }, [mediaType]);

  useEffect(() => {
    hasLibLoadedRef.current = false;
    setAllItems(initialSubs);
    setLoading(initialSubs.length === 0);
    setSyncWarning('');
    setLoadError('');
  }, [mediaType]);

  useEffect(() => {
    if (initialSubs.length === 0) return;
    if (!hasLibLoadedRef.current) {
      setAllItems(initialSubs);
      setLoading(false);
    }
  }, [initialSubs]);

  useEffect(() => {
    void load();
  }, [load, refreshSignal]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const qLower = searchQuery.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      allItems.filter(it => {
        if (statusFilter === 'ongoing' && (it.status !== 'ongoing' || !it.enabled || it.is_stalled)) return false;
        if (statusFilter === 'completed' && it.status !== 'completed') return false;
        if (statusFilter === 'stalled' && !isSubStalledOrPaused(it)) return false;
        if (qLower) {
          const compact = (v: string) => v.toLowerCase().replace(/[\s·‧・•:：!！?？,，。.、\-_—~～'"“”‘’「」『』【】\[\]()（）]+/g, '');
          const hay = `${it.title || ''} ${it.original_title || ''} ${it.subgroup || ''} ${it.bgm_id || ''} ${it.tmdb_id || ''} ${it.year || ''}`;
          if (!hay.toLowerCase().includes(qLower)) {
            const qCompact = compact(searchQuery);
            const hayCompact = compact(hay);
            const namesCompact = [it.title || '', it.original_title || ''].map(compact).filter(n => n.length >= 2);
            const directHit = qCompact && hayCompact.includes(qCompact);
            const titleContainedInQuery = namesCompact.some(n => qCompact.includes(n));
            if (!directHit && !titleContainedInQuery) return false;
          }
        }
        return true;
      }),
    [allItems, statusFilter, qLower, searchQuery],
  );

  const stalledCount = useMemo(() => allItems.filter(isSubStalledOrPaused).length, [allItems]);

  const cardGridCls =
    cardDensity === 'compact'
      ? 'grid grid-cols-1 lg:grid-cols-2 2xl:grid-cols-3 gap-2.5'
      : cardDensity === 'comfortable'
        ? 'grid grid-cols-1 xl:grid-cols-2 gap-4'
        : 'grid grid-cols-1 xl:grid-cols-2 gap-3';

  const handleToggleEnabled = async (sub: SubscriptionItem, next: boolean) => {
    try {
      await cinemaApi.updateSubscription(sub.id, {
        enabled: next,
        status: sub.status === 'completed' ? 'completed' : next ? 'ongoing' : 'paused',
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
      const errorNote = res.errors.length > 0 ? `，${res.errors.length} 项失败` : '';
      toast(`巡检 ${res.checked} 项活跃订阅，推送 ${res.dispatched} 个新资源${errorNote}`);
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

  const renderCard = (sub: SubscriptionItem) => {
    const stMeta = STATUS_BADGE[sub.status] || STATUS_BADGE.ongoing;
    const lib = sub.library_status;
    const displayCur = Math.max(sub.current_episode, lib?.episode_count ?? 0);
    const pct =
      sub.total_episodes > 0
        ? Math.min(100, Math.round((displayCur / sub.total_episodes) * 100))
        : 0;
    const posterW = cardDensity === 'compact' ? 'w-[62px]' : cardDensity === 'comfortable' ? 'w-[84px]' : 'w-[74px]';

    return (
      <div
        key={sub.id}
        className={`ef-chamfer-card p-3 bg-[var(--surface-2)] border flex gap-3 min-w-0 ${
          sub.is_stalled && mediaType !== 'movie' ? 'border-[var(--warn)]' : 'border-[var(--border)]'
        }`}
      >
        <div className={`${posterW} shrink-0 aspect-[2/3] bg-[var(--surface-3)] border border-[var(--border)] overflow-hidden self-start`}>
          {sub.poster_url && !posterErrors.has(sub.poster_url) ? (
            <img
              src={posterProxyUrl(sub.poster_url, true)}
              alt={sub.title}
              loading="lazy"
              onError={() =>
                setPosterErrors(prev => {
                  const next = new Set(prev);
                  next.add(sub.poster_url);
                  return next;
                })
              }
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
                停更 {sub.days_since_update} 天 (阈值 {stalledDays}D)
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
              ▶ 检索资源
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
  };

  // Channel-specific inline hairline sectioning inside the single WATCHLIST Panel:
  // - Anime: TV 番剧 / 剧场版 / OVA
  // - Movie: 待出源 / 已出源 (已入库 grouped into 已出源)
  // - TV: single unified list
  const sections = useMemo(() => {
    if (mediaType === 'anime') {
      const knownKinds = new Set(['tv', 'movie', 'ova']);
      const tvItems = filtered.filter(i => !i.anime_kind || i.anime_kind === 'tv');
      const movieItems = filtered.filter(i => i.anime_kind === 'movie');
      const ovaItems = filtered.filter(i => i.anime_kind === 'ova');
      const otherItems = filtered.filter(i => Boolean(i.anime_kind) && !knownKinds.has(i.anime_kind));
      return [
        { key: 'tv', label: 'TV 番剧', items: tvItems },
        { key: 'movie', label: '剧场版', items: movieItems },
        { key: 'ova', label: 'OVA', items: ovaItems },
        { key: 'other', label: '其他', items: otherItems },
      ].filter(sec => sec.items.length > 0);
    }
    if (mediaType === 'movie') {
      const pendingItems = filtered.filter(i => !isMovieReady(i));
      const readyItems = filtered.filter(isMovieReady);
      return [
        { key: 'pending', label: '待出源', items: pendingItems },
        { key: 'ready', label: '已出源', items: readyItems },
      ].filter(sec => sec.items.length > 0);
    }
    return null;
  }, [mediaType, filtered]);

  const filterBar = (
    <div className="flex items-center gap-2 flex-wrap min-w-0">
      <SearchBar
        value={searchQuery}
        onChange={setSearchQuery}
        placeholder="搜索片名或字幕组"
        clearLabel="清空订阅搜索"
      />

      <OptionGroup
        size="md"
        options={STATUS_FILTERS.map(f => ({
          value: f.value,
          label: f.value === 'stalled' && stalledCount > 0 ? `${f.label} (${stalledCount})` : f.label,
        }))}
        value={statusFilter}
        onChange={setStatusFilter}
      />
    </div>
  );

  const emptyOrLoadingNode = loading ? (
    <div className="py-12 text-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">正在加载订阅列表与媒体库状态...</div>
  ) : loadError && allItems.length === 0 ? (
    <div className="py-12 px-4 text-center flex flex-col items-center gap-3 bg-[var(--surface-2)] border border-[var(--danger)]/50">
      <div className="text-[14px] font-extrabold text-[var(--danger)]">订阅列表加载失败</div>
      <p className="m-0 max-w-[500px] text-[12.5px] text-[var(--text-2)] break-all">{loadError}</p>
      <Button size="sm" variant="outline" onClick={() => void load()}>
        ↻ 重试
      </Button>
    </div>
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
      <div className="text-[13px] text-[var(--text-3)]">当前筛选条件下暂无订阅记录。</div>
    </div>
  ) : null;

  return (
    <div className="flex flex-col gap-4">
      <Panel
        className="cm-panel"
        idx="01"
        title="WATCHLIST // 我的订阅"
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
          {filterBar}
          {syncWarning && !(loadError && allItems.length === 0) && (
            <div className="flex items-center justify-between gap-2 px-3 py-2 bg-[var(--warn-bg)] border border-[var(--warn)]/50 text-[12px] text-[var(--warn)]">
              <span className="min-w-0 break-all">{syncWarning}</span>
              <Button size="sm" variant="outline" onClick={() => void load()}>
                ↻ 重试
              </Button>
            </div>
          )}
          <div key={statusFilter} className="ef-anim-fade flex flex-col gap-3.5">
            {emptyOrLoadingNode}
            {/* TV Channel: single unified list separated by hairline divider */}
            {!emptyOrLoadingNode && sections === null && (
              <div className="pt-3.5 border-t border-[var(--border)]">
                <div className={cardGridCls}>{filtered.map(renderCard)}</div>
              </div>
            )}
            {/* Anime (TV 番剧 / 剧场版 / OVA) & Movie (待出源 / 已出源): hairline dividers + top-left section title */}
            {!emptyOrLoadingNode &&
              sections &&
              sections.map(sec => (
                <div key={sec.key} className="pt-3.5 border-t border-[var(--border)]">
                  <div className="flex items-center gap-2 mb-2.5">
                    <span className="w-1.5 h-3.5 bg-[var(--accent-ui)] shrink-0" />
                    <span className="text-[12.5px] font-extrabold tracking-[0.03em] text-[var(--text)]">
                      {sec.label}
                    </span>
                    <span className="ef-mono text-[11px] font-bold text-[var(--text-3)]">
                      {sec.items.length}
                    </span>
                  </div>
                  <div className={cardGridCls}>{sec.items.map(renderCard)}</div>
                </div>
              ))}
          </div>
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
