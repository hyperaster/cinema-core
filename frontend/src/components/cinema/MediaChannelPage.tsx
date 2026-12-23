import { useCallback, useEffect, useMemo, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  AnimeCalendarGroup,
  DiscoverFiltersMeta,
  MediaItem,
  MediaKpiSummary,
  MediaType,
} from '../../api/types';
import { Button, Dropdown, HeroBanner, KpiCard, OptionGroup, Panel, useToast } from '../endfield';
import { MediaCard } from './MediaCard';
import { MediaDetailModal } from './MediaDetailModal';
import { SubscriptionModal } from './SubscriptionModal';
import { SubscriptionsPanel } from './SubscriptionsPanel';
import { TaskPanel } from './TaskPanel';

interface MediaChannelPageProps {
  mediaType: MediaType;
  onGoSettings: () => void;
}

const CHANNEL_META: Record<
  MediaType,
  { kicker: string; title: string; subtitle: string; emptyHint: string }
> = {
  movie: {
    kicker: 'CHANNEL 01 // MOVIES',
    title: 'MOVIES // 电影频道',
    subtitle: '提供分类筛选、排行榜与近期上映发现，一键检索电影索引并下载迁移入库。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  tv: {
    kicker: 'CHANNEL 02 // SERIES',
    title: 'SERIES // 剧集频道',
    subtitle: '支持电视剧分类筛选、排行榜、近期上映发现、选季/整季下载与追剧停更监控。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  anime: {
    kicker: 'CHANNEL 03 // ANIME',
    title: 'ANIME // 动画频道',
    subtitle: '整合分类筛选、当季新番放送表与排行榜，自动区分 TV、剧场版与 OVA 归类入库。',
    emptyHint: '暂无匹配动画作品，请尝试切换筛选条件或关键词。',
  },
};

type SubTab = 'discover' | 'subs' | 'tasks';

const YEARS = (() => {
  const cur = new Date().getFullYear();
  const out = [{ value: '', label: '全部年份' }];
  for (let y = cur + 1; y >= 1990; y -= 1) {
    out.push({ value: String(y), label: `${y} 年` });
  }
  return out;
})();

const MIN_RATINGS = [
  { value: '', label: '全部评分' },
  { value: '8', label: '8.0 分以上' },
  { value: '7', label: '7.0 分以上' },
  { value: '6', label: '6.0 分以上' },
];

const DEFAULT_PERIODS = [
  { id: 'week', name: '本周' },
  { id: 'month', name: '本月' },
  { id: 'year', name: '本年' },
  { id: 'all', name: '历史' },
];

function getTodayWeekdayId(): number {
  const d = new Date().getDay();
  return d === 0 ? 7 : d;
}

const WEEKDAY_SHORT: Record<number, string> = {
  1: '周一',
  2: '周二',
  3: '周三',
  4: '周四',
  5: '周五',
  6: '周六',
  7: '周日',
};

export function MediaChannelPage({ mediaType, onGoSettings }: MediaChannelPageProps) {
  const { toast } = useToast();
  const meta = CHANNEL_META[mediaType];
  const todayWeekday = useMemo(() => getTodayWeekdayId(), []);

  const [subTab, setSubTab] = useState<SubTab>('discover');
  const [summary, setSummary] = useState<MediaKpiSummary | null>(null);
  const [taskRefresh, setTaskRefresh] = useState(0);

  // Discover state
  const [chart, setChart] = useState('discover');
  const [period, setPeriod] = useState('week');
  const [query, setQuery] = useState('');
  const [committedQuery, setCommittedQuery] = useState('');
  const [genre, setGenre] = useState('');
  const [region, setRegion] = useState('');
  const [tag, setTag] = useState('');
  const [animeKind, setAnimeKind] = useState('');
  const [year, setYear] = useState('');
  const [minRating, setMinRating] = useState('');
  const [sortBy, setSortBy] = useState(mediaType === 'anime' ? 'heat' : 'popularity.desc');
  const [page, setPage] = useState(1);

  const [items, setItems] = useState<MediaItem[]>([]);
  const [totalPages, setTotalPages] = useState(1);
  const [filtersMeta, setFiltersMeta] = useState<DiscoverFiltersMeta | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadErr, setLoadErr] = useState('');

  // Seasonal calendar state (integrated inside Anime Discover -> 当季新番)
  const [calendar, setCalendar] = useState<AnimeCalendarGroup[]>([]);
  const [calTotal, setCalTotal] = useState(0);
  const [calLoading, setCalLoading] = useState(false);
  const [selectedWeekday, setSelectedWeekday] = useState<number>(todayWeekday);

  // Detail modal & subscription modal
  const [selectedItem, setSelectedItem] = useState<MediaItem | null>(null);
  const [detailPackMode, setDetailPackMode] = useState(false);
  const [subSeedItem, setSubSeedItem] = useState<MediaItem | null>(null);
  const [subbedKeys, setSubbedKeys] = useState<Set<string>>(new Set());
  const [manualSubOpen, setManualSubOpen] = useState(false);

  const loadSummary = useCallback(async () => {
    try {
      const res = await cinemaApi.mediaSummary(mediaType);
      setSummary(res.summary);
      if (mediaType !== 'movie') {
        const sres = await cinemaApi.listSubscriptions({ media_type: mediaType });
        const keys = new Set<string>();
        for (const s of sres.items) {
          if (s.tmdb_id) keys.add(`tmdb:${s.tmdb_id}`);
          if (s.bgm_id) keys.add(`bgm:${s.bgm_id}`);
          if (s.title) keys.add(`title:${s.title.toLowerCase()}`);
        }
        setSubbedKeys(keys);
      }
    } catch {}
  }, [mediaType]);

  const isItemSubscribed = (it: MediaItem) => {
    if (mediaType === 'movie') return false;
    if (it.tmdb_id && subbedKeys.has(`tmdb:${it.tmdb_id}`)) return true;
    if (it.bgm_id && subbedKeys.has(`bgm:${it.bgm_id}`)) return true;
    return Boolean(it.title && subbedKeys.has(`title:${it.title.toLowerCase()}`));
  };

  const loadDiscover = useCallback(async () => {
    if (mediaType === 'anime' && chart === 'seasonal' && !committedQuery) return;
    setLoading(true);
    setLoadErr('');
    try {
      const res = await cinemaApi.discoverMedia(mediaType, {
        chart,
        period,
        q: committedQuery,
        genre,
        region,
        tag,
        anime_kind: animeKind,
        year,
        min_rating: minRating,
        sort_by: sortBy,
        page: String(page),
      });
      setItems(res.items);
      setTotalPages(res.total_pages);
      setFiltersMeta(res.filters);
    } catch (e) {
      setItems([]);
      setLoadErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [mediaType, chart, period, committedQuery, genre, region, tag, animeKind, year, minRating, sortBy, page]);

  const loadCalendar = useCallback(
    async (wd?: number) => {
      if (mediaType !== 'anime') return;
      setCalLoading(true);
      try {
        const res = await cinemaApi.animeCalendar(wd && wd > 0 ? wd : undefined);
        setCalendar(res.groups);
        setCalTotal(res.total);
      } catch (e) {
        toast(e instanceof Error ? e.message : String(e));
      } finally {
        setCalLoading(false);
      }
    },
    [mediaType, toast],
  );

  useEffect(() => {
    void loadSummary();
  }, [loadSummary, taskRefresh]);

  useEffect(() => {
    if (subTab === 'discover') {
      if (mediaType === 'anime' && chart === 'seasonal' && !committedQuery) {
        void loadCalendar(selectedWeekday);
      } else {
        void loadDiscover();
      }
    }
  }, [subTab, mediaType, chart, committedQuery, selectedWeekday, loadDiscover, loadCalendar]);

  // Fetch initial seasonal count for Anime KPI card
  useEffect(() => {
    if (mediaType === 'anime' && calTotal === 0) {
      cinemaApi
        .animeCalendar(todayWeekday)
        .then(res => {
          setCalendar(res.groups);
          setCalTotal(res.total);
        })
        .catch(() => {});
    }
  }, [mediaType, calTotal, todayWeekday]);

  const resetFilters = () => {
    setChart('discover');
    setPeriod('week');
    setQuery('');
    setCommittedQuery('');
    setGenre('');
    setRegion('');
    setTag('');
    setAnimeKind('');
    setYear('');
    setMinRating('');
    setSortBy(mediaType === 'anime' ? 'heat' : 'popularity.desc');
    setPage(1);
  };

  const chartOptions = useMemo(() => {
    if (filtersMeta?.charts && filtersMeta.charts.length > 0) {
      return filtersMeta.charts.map(c => ({ value: c.id, label: c.name }));
    }
    if (mediaType === 'anime') {
      return [
        { value: 'discover', label: '分类筛选' },
        { value: 'seasonal', label: '当季新番' },
        { value: 'ranking', label: '排行榜' },
      ];
    }
    return [
      { value: 'discover', label: '分类筛选' },
      { value: 'ranking', label: '排行榜' },
      { value: 'recent', label: '近期上映' },
    ];
  }, [filtersMeta, mediaType]);

  const periodOptions = useMemo(
    () => (filtersMeta?.periods || DEFAULT_PERIODS).map(p => ({ value: p.id, label: p.name })),
    [filtersMeta],
  );

  const subTabOptions = useMemo(() => {
    const taskCnt = (summary?.downloading ?? 0) + (summary?.pending_organize ?? 0);
    const subCnt = (summary?.sub_active ?? 0) + (summary?.sub_completed ?? 0);
    const stalledCnt = summary?.sub_stalled ?? 0;
    if (mediaType === 'movie') {
      return [
        { id: 'discover' as SubTab, label: '分类发现', badge: '' },
        { id: 'tasks' as SubTab, label: '下载整理', badge: taskCnt > 0 ? String(taskCnt) : '' },
      ];
    }
    if (mediaType === 'tv') {
      return [
        { id: 'discover' as SubTab, label: '分类发现', badge: '' },
        { id: 'subs' as SubTab, label: '我的订阅', badge: subCnt > 0 ? String(subCnt) : '', warn: stalledCnt > 0 },
        { id: 'tasks' as SubTab, label: '下载整理', badge: taskCnt > 0 ? String(taskCnt) : '' },
      ];
    }
    return [
      { id: 'discover' as SubTab, label: '分类发现', badge: '' },
      { id: 'subs' as SubTab, label: '我的追番', badge: subCnt > 0 ? String(subCnt) : '', warn: stalledCnt > 0 },
      { id: 'tasks' as SubTab, label: '下载整理', badge: taskCnt > 0 ? String(taskCnt) : '' },
    ];
  }, [mediaType, summary]);

  const isSeasonalView = mediaType === 'anime' && chart === 'seasonal' && !committedQuery;

  const visibleCalendarGroups = useMemo(() => {
    if (selectedWeekday === 0) return calendar;
    return calendar.filter(g => g.weekday_id === selectedWeekday);
  }, [calendar, selectedWeekday]);

  const activeDayTitle = useMemo(() => {
    if (selectedWeekday === 0) return `全周共 ${calTotal} 部`;
    const g = calendar.find(x => x.weekday_id === selectedWeekday);
    const cnt = g?.items.length ?? 0;
    return `${WEEKDAY_SHORT[selectedWeekday] || ''}${selectedWeekday === todayWeekday ? ' · 今日' : ''} (${cnt} 部)`;
  }, [calendar, calTotal, selectedWeekday, todayWeekday]);

  return (
    <section className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner
        kicker={meta.kicker}
        title={meta.title}
        desc={meta.subtitle}
        actions={
          mediaType !== 'movie' ? (
            <Button
              size="sm"
              variant="accent"
              onClick={() => {
                setSubSeedItem(null);
                setManualSubOpen(true);
              }}
            >
              + 新建订阅
            </Button>
          ) : undefined
        }
      />

      {/* 4-cell alternating white/green Endfield KPI Cards */}
      {mediaType === 'movie' ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="cursor-pointer" onClick={() => setSubTab('tasks')}>
            <KpiCard label="DOWNLOADING // 下载中" value={summary?.downloading ?? 0} sub="正在执行的电影下载任务" />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('tasks')}>
            <KpiCard label="ORGANIZED // 累计入库" value={summary?.organized ?? 0} sub="已按电影模板迁移入库" accentGreen />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('tasks')}>
            <KpiCard label="PENDING // 待处理" value={summary?.pending_organize ?? 0} sub="待整理或异常重试任务" />
          </div>
          <KpiCard label="INDEXERS // 可用索引" value={summary?.indexers ?? 0} sub="已启用且覆盖电影分类" accentGreen />
        </div>
      ) : mediaType === 'tv' ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="cursor-pointer" onClick={() => setSubTab('subs')}>
            <KpiCard label="ACTIVE SUBS // 活跃订阅" value={summary?.sub_active ?? 0} sub="持续追踪更新的连载剧集" />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('subs')}>
            <KpiCard label="COMPLETED // 已完结" value={summary?.sub_completed ?? 0} sub="已完结归档订阅数" accentGreen />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('subs')}>
            <KpiCard label="STALLED // 疑似停更" value={summary?.sub_stalled ?? 0} sub="超过阈值未检出新集" />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('tasks')}>
            <KpiCard label="ORGANIZED // 下载入库" value={summary?.organized ?? 0} sub={`可用剧集索引 ${summary?.indexers ?? 0} 个`} accentGreen />
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="cursor-pointer" onClick={() => setSubTab('subs')}>
            <KpiCard label="ACTIVE ANIME // 活跃追番" value={summary?.sub_active ?? 0} sub="持续追踪的动画订阅数" />
          </div>
          <div
            className="cursor-pointer"
            onClick={() => {
              setSubTab('discover');
              setChart('seasonal');
              setCommittedQuery('');
              setQuery('');
            }}
          >
            <KpiCard
              label="SEASONAL // 当季新番"
              value={calTotal}
              sub={`TV ${summary?.anime_kinds.tv ?? 0} · 剧场 ${summary?.anime_kinds.movie ?? 0} · OVA ${summary?.anime_kinds.ova ?? 0}`}
              accentGreen
            />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('subs')}>
            <KpiCard label="STALLED // 疑似停更" value={summary?.sub_stalled ?? 0} sub="超过阈值未检出新话" />
          </div>
          <div className="cursor-pointer" onClick={() => setSubTab('tasks')}>
            <KpiCard label="ORGANIZED // 下载入库" value={summary?.organized ?? 0} sub={`可用动画索引 ${summary?.indexers ?? 0} 个`} accentGreen />
          </div>
        </div>
      )}

      {/* Full-width Endfield View Tab Strip directly above the active Panel */}
      <div
        role="tablist"
        aria-label="频道视图切换"
        className="flex items-stretch gap-1.5 flex-wrap border-b-2 border-[var(--border-strong)] pb-0 bg-transparent"
      >
        {subTabOptions.map((tab, idx) => {
          const active = subTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setSubTab(tab.id)}
              className={`ef-pressable relative flex items-center gap-2 px-4 py-2.5 text-[13.5px] font-extrabold tracking-[0.02em] border border-b-0 cursor-pointer transition-colors -mb-[2px] ${
                active
                  ? 'ef-chamfer-btn bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] border-[var(--accent-ui)] z-[2]'
                  : 'bg-[var(--surface)] text-[var(--text-2)] border-[var(--border-strong)] hover:text-[var(--text)] hover:bg-[var(--surface-2)] hover:border-[var(--accent-ui)]'
              }`}
            >
              <span className="ef-mono text-[10.5px] opacity-75">0{idx + 1}</span>
              <span>{tab.label}</span>
              {tab.badge && (
                <span
                  className={`ef-mono text-[10.5px] px-1.5 py-[1px] font-extrabold ${
                    active
                      ? 'bg-black/18 text-[var(--accent-ui-ink)]'
                      : tab.warn
                        ? 'bg-[var(--warn)] text-[#181a1f]'
                        : 'bg-[var(--surface-3)] text-[var(--text)]'
                  }`}
                >
                  {tab.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* SubView 1: Discover (分类筛选 / 当季新番 / 排行榜 / 近期上映) */}
      {subTab === 'discover' && (
        <Panel
          idx="01"
          title={isSeasonalView ? 'SEASONAL // 当季新番放送表' : 'DISCOVER // 分类发现与榜单'}
          tag={
            committedQuery
              ? `QUERY: ${committedQuery}`
              : isSeasonalView
                ? activeDayTitle
                : `PAGE ${page}/${totalPages}`
          }
          headRight={
            isSeasonalView ? (
              <Button size="sm" variant="topbar" disabled={calLoading} onClick={() => void loadCalendar(selectedWeekday)}>
                ↻ 刷新放送表
              </Button>
            ) : undefined
          }
        >
          <div className="flex flex-col gap-3.5">
            {/* Primary 3-mode selector + Search */}
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              <OptionGroup
                options={chartOptions}
                value={chart}
                onChange={v => {
                  setChart(v);
                  setCommittedQuery('');
                  setQuery('');
                  setPage(1);
                }}
              />

              <div className="flex items-center gap-1.5 flex-1 sm:flex-initial min-w-[220px] max-w-[360px]">
                <div className="relative flex-1 min-w-0">
                  <input
                    type="text"
                    value={query}
                    onChange={e => setQuery(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') {
                        setCommittedQuery(query.trim());
                        setPage(1);
                      }
                    }}
                    placeholder="按片名搜索"
                    className="w-full px-3 py-1.5 pr-7 border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)] text-[13px] outline-none focus:border-[var(--accent-ui)]"
                  />
                  {query && (
                    <button
                      type="button"
                      onClick={() => {
                        setQuery('');
                        setCommittedQuery('');
                        setPage(1);
                      }}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-[12px] text-[var(--text-3)] hover:text-[var(--text)] bg-transparent border-0 cursor-pointer"
                    >
                      ✕
                    </button>
                  )}
                </div>
                <Button
                  size="sm"
                  variant="accent"
                  onClick={() => {
                    setCommittedQuery(query.trim());
                    setPage(1);
                  }}
                >
                  检索
                </Button>
              </div>
            </div>

            {/* Ranking time-range bar (本周 / 本月 / 本年 / 历史) */}
            {chart === 'ranking' && !committedQuery && (
              <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border)]">
                <span className="ef-mono text-[11px] font-bold text-[var(--text-3)]">PERIOD // 榜单周期</span>
                <OptionGroup
                  options={periodOptions}
                  value={period}
                  onChange={v => {
                    setPeriod(v);
                    setPage(1);
                  }}
                />
              </div>
            )}

            {/* Seasonal Anime weekday selector bar (default to today, filter any weekday) */}
            {isSeasonalView && (
              <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border)]">
                <span className="ef-mono text-[11px] font-bold text-[var(--text-3)]">AIR DAY // 放送日</span>
                <div className="flex flex-wrap items-center gap-1.5">
                  {[1, 2, 3, 4, 5, 6, 7].map(wd => {
                    const grp = calendar.find(g => g.weekday_id === wd);
                    const cnt = grp?.items.length ?? 0;
                    const active = selectedWeekday === wd;
                    const isToday = wd === todayWeekday;
                    return (
                      <button
                        key={wd}
                        type="button"
                        onClick={() => setSelectedWeekday(wd)}
                        className={`ef-pressable px-2.5 py-1.5 text-[12.5px] font-extrabold border cursor-pointer transition-colors flex items-center gap-1.5 ${
                          active
                            ? 'bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] border-[var(--accent-ui)]'
                            : 'bg-[var(--surface-2)] text-[var(--text-2)] border-[var(--border-strong)] hover:text-[var(--text)] hover:border-[var(--accent-ui)]'
                        }`}
                      >
                        <span>{WEEKDAY_SHORT[wd]}</span>
                        {isToday && (
                          <span
                            className={`ef-mono text-[9.5px] px-1 py-[0.5px] font-extrabold ${
                              active ? 'bg-black/20 text-[var(--accent-ui-ink)]' : 'bg-[var(--ok)] text-[#181a1f]'
                            }`}
                          >
                            今日
                          </span>
                        )}
                        {cnt > 0 && (
                          <span className="ef-mono text-[10.5px] opacity-80">{cnt}</span>
                        )}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    onClick={() => setSelectedWeekday(0)}
                    className={`ef-pressable px-2.5 py-1.5 text-[12.5px] font-extrabold border cursor-pointer transition-colors flex items-center gap-1.5 ${
                      selectedWeekday === 0
                        ? 'bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] border-[var(--accent-ui)]'
                        : 'bg-[var(--surface-2)] text-[var(--text-2)] border-[var(--border-strong)] hover:text-[var(--text)] hover:border-[var(--accent-ui)]'
                    }`}
                  >
                    <span>全周</span>
                    {calTotal > 0 && <span className="ef-mono text-[10.5px] opacity-80">{calTotal}</span>}
                  </button>
                </div>
              </div>
            )}

            {/* Multi-dimensional filter bar (only in 分类筛选) */}
            {chart === 'discover' && !committedQuery && (
              <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border)]">
                {mediaType === 'anime' ? (
                  <>
                    <Dropdown
                      size="sm"
                      active={Boolean(animeKind)}
                      options={(filtersMeta?.kinds || [{ id: '', name: '全部形态' }]).map(k => ({
                        value: k.id,
                        label: k.name,
                      }))}
                      value={animeKind}
                      onChange={v => {
                        setAnimeKind(v);
                        setPage(1);
                      }}
                    />
                    <Dropdown
                      size="sm"
                      active={Boolean(tag)}
                      options={(filtersMeta?.tags || [{ id: '', name: '全部标签' }]).map(t => ({
                        value: t.id,
                        label: t.name,
                      }))}
                      value={tag}
                      onChange={v => {
                        setTag(v);
                        setPage(1);
                      }}
                    />
                  </>
                ) : (
                  <>
                    <Dropdown
                      size="sm"
                      active={Boolean(genre)}
                      options={(filtersMeta?.genres || [{ id: '', name: '全部类型' }]).map(g => ({
                        value: g.id,
                        label: g.name,
                      }))}
                      value={genre}
                      onChange={v => {
                        setGenre(v);
                        setPage(1);
                      }}
                    />
                    <Dropdown
                      size="sm"
                      active={Boolean(region)}
                      options={(filtersMeta?.regions || [{ id: '', name: '全部地区' }]).map(r => ({
                        value: r.id,
                        label: r.name,
                      }))}
                      value={region}
                      onChange={v => {
                        setRegion(v);
                        setPage(1);
                      }}
                    />
                    <Dropdown
                      size="sm"
                      active={Boolean(minRating)}
                      options={MIN_RATINGS}
                      value={minRating}
                      onChange={v => {
                        setMinRating(v);
                        setPage(1);
                      }}
                    />
                  </>
                )}

                <Dropdown
                  size="sm"
                  active={Boolean(year)}
                  options={YEARS}
                  value={year}
                  onChange={v => {
                    setYear(v);
                    setPage(1);
                  }}
                />

                <Dropdown
                  size="sm"
                  options={(filtersMeta?.sorts || []).map(s => ({ value: s.id, label: s.name }))}
                  value={sortBy}
                  onChange={v => {
                    setSortBy(v);
                    setPage(1);
                  }}
                />

                <Button size="sm" variant="outline" onClick={resetFilters}>
                  重置筛选
                </Button>
              </div>
            )}

            {/* Content Area: Seasonal Calendar OR Standard Grid */}
            {isSeasonalView ? (
              calLoading ? (
                <div className="py-12 text-center ef-mono text-[12px] text-[var(--text-3)]">
                  正在拉取当季新番表与官方海报...
                </div>
              ) : visibleCalendarGroups.length === 0 ? (
                <div className="py-10 text-center text-[13px] text-[var(--text-3)]">当日暂无新番放送数据。</div>
              ) : (
                <div className="flex flex-col gap-5">
                  {visibleCalendarGroups.map(day => (
                    <div key={day.weekday_id} className="flex flex-col gap-2.5">
                      {selectedWeekday === 0 && (
                        <div className="flex items-center justify-between border-b border-[var(--border-strong)] pb-1.5">
                          <span className="text-[14px] font-extrabold text-[var(--text)]">
                            {day.weekday_cn}
                            <span className="ef-mono text-[11px] font-bold text-[var(--text-3)] ml-2 uppercase">
                              {day.weekday_en}
                            </span>
                          </span>
                          <span className="ef-mono text-[11px] text-[var(--ok)] font-bold">
                            {day.items.length} 部
                          </span>
                        </div>
                      )}
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-5 gap-3">
                        {day.items.map(it => (
                          <MediaCard
                            key={`cal-${day.weekday_id}-${it.bgm_id}`}
                            item={it}
                            subscribed={isItemSubscribed(it)}
                            onSelect={picked => {
                              setDetailPackMode(false);
                              setSelectedItem(picked);
                            }}
                          />
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )
            ) : loading ? (
              <div className="py-14 text-center ef-mono text-[12px] text-[var(--text-3)]">
                正在加载影视目录...
              </div>
            ) : loadErr ? (
              <div className="py-10 px-4 text-center flex flex-col items-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
                <div className="ef-telemetry err max-w-[520px]">{loadErr}</div>
                <div className="flex items-center gap-2">
                  <Button size="sm" variant="accent" onClick={onGoSettings}>
                    前往系统设置
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => void loadDiscover()}>
                    ↻ 重试加载
                  </Button>
                </div>
              </div>
            ) : items.length === 0 ? (
              <div className="py-12 px-4 text-center flex flex-col items-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
                <div className="text-[13px] text-[var(--text-2)]">{meta.emptyHint}</div>
                <Button size="sm" variant="outline" onClick={resetFilters}>
                  重置筛选
                </Button>
              </div>
            ) : (
              <>
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-5 gap-3">
                  {items.map(it => (
                    <MediaCard
                      key={`${it.source}-${it.tmdb_id || it.bgm_id}`}
                      item={it}
                      subscribed={isItemSubscribed(it)}
                      onSelect={picked => {
                        setDetailPackMode(false);
                        setSelectedItem(picked);
                      }}
                    />
                  ))}
                </div>

                {/* Pagination */}
                <div className="pt-2 border-t border-[var(--border)] flex items-center justify-between gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={page <= 1}
                    onClick={() => {
                      setPage(p => Math.max(1, p - 1));
                      window.scrollTo({ top: 0, behavior: 'smooth' });
                    }}
                  >
                    ← 上一页
                  </Button>
                  <span className="ef-mono text-[11.5px] font-bold text-[var(--text-2)]">
                    PAGE {page} / {totalPages}
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={page >= totalPages}
                    onClick={() => {
                      setPage(p => Math.min(totalPages, p + 1));
                      window.scrollTo({ top: 0, behavior: 'smooth' });
                    }}
                  >
                    下一页 →
                  </Button>
                </div>
              </>
            )}
          </div>
        </Panel>
      )}

      {/* SubView 2: Subscriptions & Stalled Monitor */}
      {subTab === 'subs' && mediaType !== 'movie' && (
        <SubscriptionsPanel
          mediaType={mediaType}
          refreshSignal={taskRefresh}
          onChanged={() => setTaskRefresh(n => n + 1)}
          onOpenPackDownload={it => {
            setDetailPackMode(true);
            setSelectedItem(it);
          }}
        />
      )}

      {/* SubView 3: Bound Download & Organize Tasks */}
      {subTab === 'tasks' && (
        <TaskPanel
          mediaType={mediaType}
          refreshSignal={taskRefresh}
          onChanged={() => setTaskRefresh(n => n + 1)}
        />
      )}

      <MediaDetailModal
        open={Boolean(selectedItem)}
        item={selectedItem}
        initialPackMode={detailPackMode}
        onClose={() => {
          setSelectedItem(null);
          setDetailPackMode(false);
        }}
        onTaskCreated={() => {
          setTaskRefresh(n => n + 1);
          setSubTab('tasks');
        }}
        onSubscribe={
          mediaType !== 'movie'
            ? it => {
                setSelectedItem(null);
                setSubSeedItem(it);
              }
            : undefined
        }
      />

      {mediaType !== 'movie' && (
        <SubscriptionModal
          open={Boolean(subSeedItem) || manualSubOpen}
          mediaType={mediaType}
          editing={null}
          seedMedia={subSeedItem}
          onClose={() => {
            setSubSeedItem(null);
            setManualSubOpen(false);
          }}
          onSaved={() => {
            setTaskRefresh(n => n + 1);
            setSubTab('subs');
          }}
        />
      )}
    </section>
  );
}
