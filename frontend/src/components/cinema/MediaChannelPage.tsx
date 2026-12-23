import { useCallback, useEffect, useMemo, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  AnimeCalendarGroup,
  DiscoverFiltersMeta,
  MediaItem,
  MediaKpiSummary,
  MediaType,
  SubscriptionItem,
} from '../../api/types';
import { Button, Dropdown, HeroBanner, KpiCard, Panel, useToast } from '../endfield';
import { MediaCard } from './MediaCard';
import { MediaDetailModal } from './MediaDetailModal';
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
    subtitle: '专注纯电视剧分类榜单发现、按字幕组追剧订阅、整季与单集点按下载入库。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  anime: {
    kicker: 'CHANNEL 03 // ANIME',
    title: 'ANIME // 动画频道',
    subtitle: '整合分类筛选、当季新番放送表与排行榜，按字幕组精准追番并区分 TV、剧场版与 OVA 入库。',
    emptyHint: '暂无匹配动画作品，请尝试切换筛选条件或关键词。',
  },
};

type SubTab = 'discover' | 'subs' | 'tasks';

const MIN_RATINGS = [
  { value: '', label: '全部评分' },
  { value: '9', label: '9.0 分以上' },
  { value: '8', label: '8.0 分以上' },
  { value: '7', label: '7.0 分以上' },
  { value: '6', label: '6.0 分以上' },
];

const DEFAULT_PERIODS = [
  { id: 'week', name: '本周榜' },
  { id: 'month', name: '本月榜' },
  { id: 'year', name: '本年榜' },
  { id: 'all', name: '历史榜' },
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

const chipCls = (active: boolean) =>
  `ef-pressable px-3 py-1.5 text-[12px] font-bold border cursor-pointer inline-flex items-center gap-1.5 whitespace-nowrap ${
    active
      ? 'ef-active-accent bg-[var(--accent-ui)] border-[var(--accent-ui)] text-[var(--accent-ui-ink)]'
      : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text-2)] hover:text-[var(--text)] hover:border-[var(--text-2)]'
  }`;

export function MediaChannelPage({ mediaType, onGoSettings }: MediaChannelPageProps) {
  const { toast } = useToast();
  const meta = CHANNEL_META[mediaType];
  const todayWeekday = useMemo(() => getTodayWeekdayId(), []);

  // Dynamically build year list from live runtime clock (never hardcoded at build time)
  const yearOptions = useMemo(() => {
    const cur = new Date().getFullYear();
    const out = [{ value: '', label: '全部年份' }];
    for (let y = cur + 1; y >= 1990; y -= 1) {
      out.push({ value: String(y), label: `${y} 年` });
    }
    return out;
  }, []);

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

  // Detail modal & subscriptions cache
  const [selectedItem, setSelectedItem] = useState<MediaItem | null>(null);
  const [subsList, setSubsList] = useState<SubscriptionItem[]>([]);
  const [subbedKeys, setSubbedKeys] = useState<Set<string>>(new Set());

  const loadSummary = useCallback(async () => {
    try {
      const res = await cinemaApi.mediaSummary(mediaType);
      setSummary(res.summary);
      if (mediaType !== 'movie') {
        const sres = await cinemaApi.listSubscriptions({ media_type: mediaType });
        setSubsList(sres.items);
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
    ];
  }, [filtersMeta, mediaType]);

  const periodOptions = useMemo(
    () =>
      (filtersMeta?.periods || DEFAULT_PERIODS).map(p => ({
        value: p.id,
        label: p.name.endsWith('榜') ? p.name : `${p.name}榜`,
      })),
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
      <HeroBanner kicker={meta.kicker} title={meta.title} desc={meta.subtitle} />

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

      {/* VoiceHub-style Compact Square Chip Navigation Bar */}
      <div className="bg-[var(--surface)] border border-[var(--border)] px-3 py-2.5 flex items-center justify-between gap-2.5 flex-wrap">
        <div className="flex items-center gap-1.5 flex-wrap" role="tablist" aria-label="频道视图切换">
          {subTabOptions.map(tab => {
            const active = subTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSubTab(tab.id)}
                className={chipCls(active)}
              >
                <span>{tab.label}</span>
                {tab.badge && (
                  <span
                    className={`ef-mono text-[10px] px-1 py-[0.5px] font-extrabold ${
                      active
                        ? 'bg-black/20 text-[var(--accent-ui-ink)]'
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
        <span className="ef-mono text-[11px] font-bold text-[var(--text-3)] ml-auto">
          VIEW // 频道视图切换
        </span>
      </div>

      {/* SubView 1: Discover */}
      {subTab === 'discover' && (
        <div className="cm-anim-view">
          <Panel
            className="cm-panel"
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
              {/* VoiceHub-style Inline Search + Mode Chips */}
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <div className="flex-1 basis-[240px] min-w-0 flex items-center gap-2 px-3 bg-[var(--surface-2)] border border-[var(--border-strong)] focus-within:border-[var(--accent-ui)]">
                  <span className="ef-mono text-[11px] font-bold text-[var(--accent-tag-fg)] shrink-0">
                    SEARCH &gt;
                  </span>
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
                    className="flex-1 min-w-0 border-0 bg-transparent text-[var(--text)] py-1.5 text-[13px] outline-none"
                  />
                  {query && (
                    <button
                      type="button"
                      aria-label="清空搜索"
                      onClick={() => {
                        setQuery('');
                        setCommittedQuery('');
                        setPage(1);
                      }}
                      className="border-0 bg-transparent text-[var(--text-3)] hover:text-[var(--text)] text-[12px] font-bold px-1 cursor-pointer shrink-0"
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

                <div className="flex items-center gap-1 flex-wrap">
                  {chartOptions.map(c => (
                    <button
                      key={c.value}
                      type="button"
                      onClick={() => {
                        setChart(c.value);
                        setCommittedQuery('');
                        setQuery('');
                        setPage(1);
                      }}
                      className={chipCls(chart === c.value && !committedQuery)}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Filter Bar for BOTH 分类筛选 AND 排行榜 (with sort swapped to period in ranking) */}
              {!isSeasonalView && !committedQuery && (
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border)]">
                  <div className="flex flex-wrap items-center gap-2">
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
                      options={yearOptions}
                      value={year}
                      onChange={v => {
                        setYear(v);
                        setPage(1);
                      }}
                    />

                    {/* In Discover: Sort Dropdown (includes 近期上映). In Ranking: Time Period Dropdown */}
                    {chart === 'ranking' ? (
                      <Dropdown
                        size="sm"
                        active
                        options={periodOptions}
                        value={period}
                        onChange={v => {
                          setPeriod(v);
                          setPage(1);
                        }}
                      />
                    ) : (
                      <Dropdown
                        size="sm"
                        options={(filtersMeta?.sorts || []).map(s => ({ value: s.id, label: s.name }))}
                        value={sortBy}
                        onChange={v => {
                          setSortBy(v);
                          setPage(1);
                        }}
                      />
                    )}

                    <Button size="sm" variant="outline" onClick={resetFilters}>
                      重置筛选
                    </Button>
                  </div>

                  {/* Right-flush descriptive label */}
                  <span className="ef-mono text-[11px] font-bold text-[var(--text-3)] ml-auto text-right">
                    {chart === 'ranking' ? 'PERIOD // 榜单周期与分类' : 'FILTER // 分类筛选条件'}
                  </span>
                </div>
              )}

              {/* Seasonal Anime weekday selector bar (controls left, label flush right) */}
              {isSeasonalView && (
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border)]">
                  <div className="flex flex-wrap items-center gap-1">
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
                          className={chipCls(active)}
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
                          {cnt > 0 && <span className="ef-mono text-[10px] opacity-80">{cnt}</span>}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      onClick={() => setSelectedWeekday(0)}
                      className={chipCls(selectedWeekday === 0)}
                    >
                      <span>全周</span>
                      {calTotal > 0 && <span className="ef-mono text-[10px] opacity-80">{calTotal}</span>}
                    </button>
                  </div>

                  <span className="ef-mono text-[11px] font-bold text-[var(--text-3)] ml-auto text-right">
                    AIR DAY // 当季放送日
                  </span>
                </div>
              )}

              {/* Content Area (Anti-shake: keep grid mounted while reloading) */}
              {isSeasonalView ? (
                calLoading && visibleCalendarGroups.length === 0 ? (
                  <div className="min-h-[380px] grid place-items-center ef-mono text-[12px] text-[var(--text-3)]">
                    正在拉取当季新番表与官方海报...
                  </div>
                ) : visibleCalendarGroups.length === 0 ? (
                  <div className="min-h-[260px] grid place-items-center text-[13px] text-[var(--text-3)]">
                    当日暂无新番放送数据。
                  </div>
                ) : (
                  <div className={`flex flex-col gap-5 transition-opacity duration-150 ${calLoading ? 'opacity-55 pointer-events-none' : ''}`}>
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
                        <div className="cm-poster-grid">
                          {day.items.map(it => (
                            <MediaCard
                              key={`cal-${day.weekday_id}-${it.bgm_id}`}
                              item={it}
                              subscribed={isItemSubscribed(it)}
                              onSelect={picked => setSelectedItem(picked)}
                            />
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )
              ) : loading && items.length === 0 ? (
                <div className="min-h-[420px] grid place-items-center ef-mono text-[12px] text-[var(--text-3)]">
                  正在加载影视目录...
                </div>
              ) : loadErr ? (
                <div className="min-h-[260px] py-10 px-4 text-center flex flex-col items-center justify-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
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
                <div className="min-h-[260px] py-12 px-4 text-center flex flex-col items-center justify-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
                  <div className="text-[13px] text-[var(--text-2)]">{meta.emptyHint}</div>
                  <Button size="sm" variant="outline" onClick={resetFilters}>
                    重置筛选
                  </Button>
                </div>
              ) : (
                <>
                  <div className={`cm-poster-grid transition-opacity duration-150 ${loading ? 'opacity-55 pointer-events-none' : ''}`}>
                    {items.map(it => (
                      <MediaCard
                        key={`${it.source}-${it.tmdb_id || it.bgm_id}`}
                        item={it}
                        subscribed={isItemSubscribed(it)}
                        onSelect={picked => setSelectedItem(picked)}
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
        </div>
      )}

      {/* SubView 2: Subscriptions & Stalled Monitor */}
      {subTab === 'subs' && mediaType !== 'movie' && (
        <div className="cm-anim-view">
          <SubscriptionsPanel
            mediaType={mediaType}
            refreshSignal={taskRefresh}
            onChanged={() => setTaskRefresh(n => n + 1)}
            onOpenPackDownload={it => setSelectedItem(it)}
          />
        </div>
      )}

      {/* SubView 3: Bound Download & Organize Tasks */}
      {subTab === 'tasks' && (
        <div className="cm-anim-view">
          <TaskPanel
            mediaType={mediaType}
            refreshSignal={taskRefresh}
            onChanged={() => setTaskRefresh(n => n + 1)}
          />
        </div>
      )}

      <MediaDetailModal
        open={Boolean(selectedItem)}
        item={selectedItem}
        existingSubs={subsList}
        onClose={() => setSelectedItem(null)}
        onTaskCreated={() => {
          setTaskRefresh(n => n + 1);
          setSubTab('tasks');
        }}
        onSubscribed={() => {
          setTaskRefresh(n => n + 1);
        }}
      />
    </section>
  );
}
