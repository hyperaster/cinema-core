import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  AnimeCalendarGroup,
  BrowseLayout,
  CardDensity,
  DiscoverFiltersMeta,
  DiscoverResponse,
  MediaItem,
  MediaKpiSummary,
  MediaType,
  PosterPageSize,
  SubscriptionItem,
} from '../../api/types';
import { Button, Dropdown, HeroBanner, KpiCard, Panel, SearchBar, useToast } from '../endfield';
import { DownloadsPanel } from './DownloadsPanel';
import { InventoryPanel } from './InventoryPanel';
import { MediaCard } from './MediaCard';
import { MediaDetailModal } from './MediaDetailModal';
import { SubscriptionsPanel } from './SubscriptionsPanel';

interface MediaChannelPageProps {
  mediaType: MediaType;
  browseLayout: BrowseLayout;
  cardDensity: CardDensity;
  pageSize: PosterPageSize;
  inventoryMonitorEnabled: boolean;
  resetTick?: number;
  onGoSettings: () => void;
}

const CHANNEL_META: Record<
  MediaType,
  { kicker: string; title: string; subtitle: string; emptyHint: string }
> = {
  movie: {
    kicker: 'CHANNEL 01 // MOVIES',
    title: 'MOVIES // 电影档案库',
    subtitle: '提供分类筛选、排行榜与新片出源订阅监控，自动检索资源并下载迁移入库。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  tv: {
    kicker: 'CHANNEL 02 // SERIES',
    title: 'SERIES // 剧集档案库',
    subtitle: '专注纯电视剧分类榜单发现、按字幕组订阅更新、单集点按下载与媒体库状态同步。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  anime: {
    kicker: 'CHANNEL 03 // ANIME',
    title: 'ANIME // 动画档案库',
    subtitle: '整合分类筛选、当季新番放送表与排行榜，按字幕组精准订阅并自动归类入库。',
    emptyHint: '暂无匹配动画作品，请尝试切换筛选条件或关键词。',
  },
};

type SubTab = 'discover' | 'subs' | 'inventory' | 'downloads';

const MIN_RATINGS = [
  { value: '', label: '全部评分' },
  { value: '9', label: '9.0 分以上' },
  { value: '8', label: '8.0 分以上' },
  { value: '7', label: '7.0 分以上' },
  { value: '6', label: '6.0 分以上' },
];

const DEFAULT_PERIODS = [
  { id: 'all', name: '历史榜' },
  { id: 'week', name: '本周榜' },
  { id: 'month', name: '本月榜' },
  { id: 'year', name: '本年榜' },
];

const DISCOVER_CACHE_TTL_MS = 5 * 60 * 1000;
const DISCOVER_CACHE = new Map<string, { ts: number; data: DiscoverResponse }>();

function cacheGet(key: string): DiscoverResponse | null {
  const hit = DISCOVER_CACHE.get(key);
  if (!hit) return null;
  if (Date.now() - hit.ts > DISCOVER_CACHE_TTL_MS) {
    DISCOVER_CACHE.delete(key);
    return null;
  }
  return hit.data;
}

function cacheSet(key: string, data: DiscoverResponse): void {
  if (DISCOVER_CACHE.size >= 80) {
    const firstKey = DISCOVER_CACHE.keys().next().value;
    if (firstKey) DISCOVER_CACHE.delete(firstKey);
  }
  DISCOVER_CACHE.set(key, { ts: Date.now(), data });
}

const _SEASON_DIGITS: Record<string, number> = {
  一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10,
};

function parseCjkNumber(raw: string): number | null {
  const t = raw.trim();
  if (/^\d+$/.test(t)) return Number(t);
  if (!t) return null;
  if (t.includes('十')) {
    const [a, b] = t.split('十');
    const tens = a ? (_SEASON_DIGITS[a] ?? 0) : 1;
    const ones = b ? (_SEASON_DIGITS[b] ?? 0) : 0;
    const out = tens * 10 + ones;
    return out > 0 ? out : null;
  }
  return _SEASON_DIGITS[t] ?? null;
}

function extractSeasonHint(raw: string): number | null {
  const text = (raw || '').trim();
  if (!text) return null;
  const cjk = text.match(/第\s*(\d+|[一二两三四五六七八九十]+)\s*[季期]/);
  if (cjk) {
    const n = parseCjkNumber(cjk[1]);
    if (n) return n;
  }
  const en = text.match(/\bseason\s*(\d{1,2})\b/i);
  if (en) return Number(en[1]) || null;
  const short = text.match(/(?<![A-Za-z0-9])S(\d{1,2})(?![0-9])/i);
  if (short) return Number(short[1]) || null;
  return null;
}

function normalizeTitleText(raw: string): string {
  return (raw || '')
    .toLowerCase()
    .replace(/[\s·‧・•:：!！?？,，。.、\-_—~～'"“”‘’「」『』【】\[\]()（）]+/g, '');
}

function stripSeasonSuffix(raw: string): string {
  return raw
    .replace(/第(?:\d+|[一二两三四五六七八九十]+)[季期]/g, '')
    .replace(/season\d{1,2}/g, '')
    .replace(/(?<![a-z0-9])s\d{1,2}(?![0-9])/g, '');
}

function titlesOverlap(a: string, b: string): boolean {
  const na = normalizeTitleText(a);
  const nb = normalizeTitleText(b);
  if (!na || !nb) return false;
  if (na === nb) return true;
  const ba = stripSeasonSuffix(na);
  const bb = stripSeasonSuffix(nb);
  return Boolean(ba && bb && ba === bb);
}

function itemSeasonNumber(item: MediaItem): number {
  if (item.seasons && item.seasons.length === 1) {
    return Number(item.seasons[0].season_number) || 1;
  }
  return extractSeasonHint(item.title) ?? extractSeasonHint(item.original_title) ?? 1;
}

function subscriptionMatchesItem(sub: SubscriptionItem, item: MediaItem): boolean {
  if (sub.media_type && item.media_type && sub.media_type !== item.media_type) return false;
  if (item.media_type === 'anime' && item.anime_kind && sub.anime_kind && item.anime_kind !== sub.anime_kind) {
    return false;
  }
  const itemBgm = String(item.bgm_id || '').trim();
  const subBgm = String(sub.bgm_id || '').trim();
  const itemTmdb = String(item.tmdb_id || '').trim();
  const subTmdb = String(sub.tmdb_id || '').trim();
  // Never fall back to fuzzy title matching when both sides carry conflicting strong IDs.
  if (itemBgm && subBgm) return itemBgm === subBgm;
  if (itemTmdb && subTmdb && itemTmdb !== subTmdb) return false;

  const skipSeason = item.media_type !== 'anime' || item.anime_kind === 'movie' || sub.anime_kind === 'movie';
  if (!skipSeason && itemSeasonNumber(item) !== (Number(sub.season) || 1)) return false;
  if (itemTmdb && subTmdb && itemTmdb === subTmdb) return true;

  const itemYear = String(item.year || '').trim();
  const subYear = String(sub.year || '').trim();
  if (itemYear && subYear && itemYear !== subYear) return false;
  return (
    titlesOverlap(item.title, sub.title) ||
    (Boolean(item.original_title) && Boolean(sub.original_title) && titlesOverlap(item.original_title, sub.original_title))
  );
}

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

const viewChipCls = (active: boolean) =>
  `ef-pressable h-[32px] px-3 text-[12px] font-bold border cursor-pointer inline-flex items-center justify-center gap-1.5 whitespace-nowrap ${
    active
      ? 'ef-active-accent bg-[var(--accent-ui)] border-[var(--accent-ui)] text-[var(--accent-ui-ink)]'
      : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text-2)] hover:text-[var(--text)] hover:border-[var(--text-2)]'
  }`;

const row1ChipCls = (active: boolean) =>
  `ef-pressable h-[36px] px-3 text-[12.5px] font-bold border cursor-pointer inline-flex items-center justify-center gap-1.5 whitespace-nowrap ${
    active
      ? 'ef-active-accent bg-[var(--accent-ui)] border-[var(--accent-ui)] text-[var(--accent-ui-ink)]'
      : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text-2)] hover:text-[var(--text)] hover:border-[var(--text-2)]'
  }`;

const row2ChipCls = (active: boolean) =>
  `ef-pressable h-[32px] px-2.5 text-[12px] font-bold border cursor-pointer inline-flex items-center justify-center gap-1.5 whitespace-nowrap ${
    active
      ? 'ef-active-accent bg-[var(--accent-ui)] border-[var(--accent-ui)] text-[var(--accent-ui-ink)]'
      : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text-2)] hover:text-[var(--text)] hover:border-[var(--text-2)]'
  }`;

export function MediaChannelPage({
  mediaType,
  browseLayout,
  cardDensity,
  pageSize,
  inventoryMonitorEnabled,
  resetTick,
  onGoSettings,
}: MediaChannelPageProps) {
  const { toast } = useToast();
  const meta = CHANNEL_META[mediaType];
  const todayWeekday = useMemo(() => getTodayWeekdayId(), []);
  const currentYear = useMemo(() => new Date().getFullYear(), []);

  // Discover allows curYear + 1 (for upcoming movie monitoring); Ranking strictly caps at curYear
  const discoverYearOptions = useMemo(() => {
    const out = [{ value: '', label: '全部年份' }];
    for (let y = currentYear + 1; y >= 1990; y -= 1) {
      out.push({ value: String(y), label: `${y} 年` });
    }
    return out;
  }, [currentYear]);

  const rankingYearOptions = useMemo(() => {
    const out = [{ value: '', label: '全部年份' }];
    for (let y = currentYear; y >= 1990; y -= 1) {
      out.push({ value: String(y), label: `${y} 年` });
    }
    return out;
  }, [currentYear]);

  const [subTab, setSubTab] = useState<SubTab>('discover');
  const [summary, setSummary] = useState<MediaKpiSummary | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  // Discover state (Ranking defaults to 'all' / 历史榜, unhighlighted until changed)
  const [chart, setChart] = useState('discover');
  const [period, setPeriod] = useState('all');
  const [query, setQuery] = useState('');
  const [committedQuery, setCommittedQuery] = useState('');

  // Auto-commit search input after brief debounce so no separate 检索 button is needed (matches VOICE HUB)
  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed === committedQuery) return;
    const t = window.setTimeout(() => {
      setCommittedQuery(trimmed);
      setPage(1);
    }, 350);
    return () => window.clearTimeout(t);
  }, [query, committedQuery]);
  const [genre, setGenre] = useState('');
  const [region, setRegion] = useState('');
  const [tag, setTag] = useState('');
  const [animeKind, setAnimeKind] = useState('');
  const [year, setYear] = useState('');
  const [minRating, setMinRating] = useState('');
  const defaultSortBy = mediaType === 'anime' ? 'heat' : 'popularity.desc';
  const [sortBy, setSortBy] = useState(defaultSortBy);
  const [hideInLib, setHideInLib] = useState(false);
  const [page, setPage] = useState(1);

  const [items, setItems] = useState<MediaItem[]>([]);
  const [totalPages, setTotalPages] = useState(1);
  const [totalResults, setTotalResults] = useState(0);
  const [filtersMeta, setFiltersMeta] = useState<DiscoverFiltersMeta | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadErr, setLoadErr] = useState('');
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const prevLayoutSizeRef = useRef(`${browseLayout}:${pageSize}`);
  const discoverReqSeqRef = useRef(0);

  // Seasonal calendar state (Mon-Sun only, no 全周)
  const [calendar, setCalendar] = useState<AnimeCalendarGroup[]>([]);
  const [calLoading, setCalLoading] = useState(false);
  const [selectedWeekday, setSelectedWeekday] = useState<number>(todayWeekday);

  // Detail modal & subscriptions / download badge cache
  const [selectedItem, setSelectedItem] = useState<MediaItem | null>(null);
  const [selectedSeason, setSelectedSeason] = useState<number | undefined>(undefined);
  const [subsList, setSubsList] = useState<SubscriptionItem[]>([]);
  const [dlSummary, setDlSummary] = useState<{ open: number; warning: number } | null>(null);
  const resetTickRef = useRef(resetTick);

  useEffect(() => {
    if (resetTickRef.current === resetTick) return;
    resetTickRef.current = resetTick;
    setSubTab('discover');
    setSelectedItem(null);
  }, [resetTick]);

  useEffect(() => {
    if (!inventoryMonitorEnabled && subTab === 'inventory') {
      setSubTab('discover');
    }
  }, [inventoryMonitorEnabled, subTab]);

  const handleQuickSearchFromSub = useCallback((sub: SubscriptionItem) => {
    const item: MediaItem = {
      source: sub.media_type === 'anime' && sub.bgm_id ? 'bangumi' : 'tmdb',
      media_type: sub.media_type,
      anime_kind: sub.anime_kind || '',
      tmdb_id: sub.tmdb_id,
      bgm_id: sub.bgm_id,
      title: sub.title,
      original_title: sub.original_title || sub.title,
      year: sub.year,
      release_date: '',
      rating: 0,
      overview: '',
      poster_url: sub.poster_url,
      eps: sub.total_episodes || undefined,
      season_episode_count: sub.total_episodes || undefined,
      season_episode_offset: Math.abs(Number(sub.episode_offset) || 0) || undefined,
    };
    setSelectedSeason(sub.season || 1);
    setSelectedItem(item);
  }, []);

  const handleSelectItem = useCallback((picked: MediaItem) => {
    setSelectedSeason(undefined);
    setSelectedItem(picked);
  }, []);

  const discoverAbortRef = useRef<AbortController | null>(null);
  const calendarAbortRef = useRef<AbortController | null>(null);
  const summaryAbortRef = useRef<AbortController | null>(null);
  const summarySeqRef = useRef(0);

  const loadSummary = useCallback(async () => {
    const seq = ++summarySeqRef.current;
    summaryAbortRef.current?.abort();
    const ctrl = new AbortController();
    summaryAbortRef.current = ctrl;

    const [summaryRes, subsRes] = await Promise.allSettled([
      cinemaApi.mediaSummary(mediaType, ctrl.signal),
      cinemaApi.listSubscriptions({ media_type: mediaType }, { signal: ctrl.signal }),
    ]);
    if (ctrl.signal.aborted || seq !== summarySeqRef.current) return;
    if (summaryRes.status === 'fulfilled') {
      setSummary(summaryRes.value.summary);
    }
    if (subsRes.status === 'fulfilled') {
      setSubsList(subsRes.value.items);
    }
    try {
      const dres = await cinemaApi.mediaDownloads(mediaType, ctrl.signal);
      if (ctrl.signal.aborted || seq !== summarySeqRef.current) return;
      const items = dres.items || [];
      setDlSummary({
        open: items.filter(it => it.status !== 'organized').length,
        warning: dres.counts?.warning ?? 0,
      });
    } catch {
      if (!ctrl.signal.aborted && seq === summarySeqRef.current) {
        setDlSummary(null);
      }
    }
  }, [mediaType]);

  const isItemSubscribed = (it: MediaItem) => subsList.some(sub => subscriptionMatchesItem(sub, it));

  const bumpRefresh = useCallback(() => {
    DISCOVER_CACHE.clear();
    setRefreshTick(n => n + 1);
  }, []);

  const requestNextPage = () => {
    if (loading || loadingMore || page >= totalPages) return;
    setLoadingMore(true);
    setPage(p => (p < totalPages ? p + 1 : p));
  };

  const discoverParams = useMemo(() => {
    const params: Record<string, string> = {
      chart,
      q: committedQuery,
      genre,
      region,
      tag,
      anime_kind: animeKind,
      year,
      min_rating: minRating,
      page: String(page),
      page_size: String(pageSize),
    };
    if (chart === 'ranking') {
      params.period = period;
    } else {
      params.sort_by = sortBy;
    }
    return params;
  }, [chart, period, committedQuery, genre, region, tag, animeKind, year, minRating, sortBy, page, pageSize]);

  useEffect(() => {
    const sig = `${browseLayout}:${pageSize}`;
    if (prevLayoutSizeRef.current !== sig) {
      prevLayoutSizeRef.current = sig;
      setPage(1);
      setItems([]);
    }
  }, [browseLayout, pageSize]);

  const loadDiscover = useCallback(
    async (bypassCache = false) => {
      if (mediaType === 'anime' && chart === 'seasonal' && !committedQuery) return;
      const append = browseLayout === 'waterfall' && page > 1;
      const cacheKey = `${mediaType}:${JSON.stringify(discoverParams)}`;
      const applyResult = (res: DiscoverResponse) => {
        setItems(prev => {
          if (!append) return res.items;
          const seen = new Set(prev.map(x => `${x.source}-${x.tmdb_id || x.bgm_id || x.title}`));
          const extra = res.items.filter(x => !seen.has(`${x.source}-${x.tmdb_id || x.bgm_id || x.title}`));
          return prev.concat(extra);
        });
        setTotalPages(res.total_pages);
        setTotalResults(res.total_results);
        setFiltersMeta(res.filters);
        setLoadErr('');
        if (Number.isInteger(res.page) && res.page > 0 && res.page !== page) {
          setPage(res.page);
        }
      };

      if (!bypassCache) {
        const cached = cacheGet(cacheKey);
        if (cached) {
          discoverReqSeqRef.current += 1;
          discoverAbortRef.current?.abort();
          applyResult(cached);
          setLoading(false);
          setLoadingMore(false);
          return;
        }
      }

      const reqSeq = ++discoverReqSeqRef.current;
      discoverAbortRef.current?.abort();
      const ctrl = new AbortController();
      discoverAbortRef.current = ctrl;

      if (append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
      }
      setLoadErr('');
      try {
        const res = await cinemaApi.discoverMedia(mediaType, discoverParams, ctrl.signal);
        if (ctrl.signal.aborted || reqSeq !== discoverReqSeqRef.current) return;
        cacheSet(cacheKey, res);
        applyResult(res);
      } catch (e) {
        if (ctrl.signal.aborted || reqSeq !== discoverReqSeqRef.current || (e instanceof DOMException && e.name === 'AbortError')) return;
        if (!append) setItems([]);
        setLoadErr(e instanceof Error ? e.message : String(e));
      } finally {
        if (!ctrl.signal.aborted && reqSeq === discoverReqSeqRef.current) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [mediaType, chart, committedQuery, discoverParams, browseLayout, page],
  );

  const loadCalendar = useCallback(
    async () => {
      if (mediaType !== 'anime') return;
      calendarAbortRef.current?.abort();
      const ctrl = new AbortController();
      calendarAbortRef.current = ctrl;

      setCalLoading(true);
      try {
        const res = await cinemaApi.animeCalendar(undefined, ctrl.signal);
        if (ctrl.signal.aborted) return;
        setCalendar(res.groups);
      } catch (e) {
        if (ctrl.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) return;
        toast(e instanceof Error ? e.message : String(e));
      } finally {
        if (!ctrl.signal.aborted) setCalLoading(false);
      }
    },
    [mediaType, toast],
  );

  useEffect(() => {
    void loadSummary();
  }, [loadSummary, refreshTick]);

  // Debounce rapid filter switches (200ms) while aborting stale requests so clicks never pile up
  useEffect(() => {
    if (subTab !== 'discover') {
      discoverAbortRef.current?.abort();
      return;
    }
    if (mediaType === 'anime' && chart === 'seasonal' && !committedQuery) {
      discoverAbortRef.current?.abort();
      void loadCalendar();
      return;
    }
    const cacheKey = `${mediaType}:${JSON.stringify(discoverParams)}`;
    if (cacheGet(cacheKey)) {
      void loadDiscover(false);
      return;
    }
    discoverAbortRef.current?.abort();
    const timer = window.setTimeout(() => {
      void loadDiscover(false);
    }, 200);
    return () => window.clearTimeout(timer);
  }, [subTab, mediaType, chart, committedQuery, discoverParams, loadDiscover, loadCalendar, refreshTick]);

  useEffect(() => {
    return () => {
      discoverAbortRef.current?.abort();
      calendarAbortRef.current?.abort();
      summaryAbortRef.current?.abort();
    };
  }, []);

  // Waterfall IntersectionObserver (matches VOICE HUB LibraryPage)
  useEffect(() => {
    if (subTab !== 'discover' || browseLayout !== 'waterfall') return;
    if (mediaType === 'anime' && chart === 'seasonal' && !committedQuery) return;
    if (loading || loadingMore || loadErr || page >= totalPages) return;
    const el = sentinelRef.current;
    if (!el) return;
    const obs = new IntersectionObserver(
      entries => {
        if (entries.some(e => e.isIntersecting)) {
          if (loading || loadingMore) return;
          setLoadingMore(true);
          setPage(p => (p < totalPages ? p + 1 : p));
        }
      },
      { rootMargin: '260px' },
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [subTab, browseLayout, mediaType, chart, committedQuery, loading, loadingMore, loadErr, page, totalPages]);

  const resetFilters = () => {
    setPeriod('all');
    setQuery('');
    setCommittedQuery('');
    setGenre('');
    setRegion('');
    setTag('');
    setAnimeKind('');
    setYear('');
    setMinRating('');
    setSortBy(defaultSortBy);
    setHideInLib(false);
    setPage(1);
  };

  // Mutual exclusion by HIDING conflicting options instead of silently unchecking them (#4)
  const hideYearControl =
    (chart === 'ranking' && (period === 'week' || period === 'month')) ||
    (chart === 'discover' && sortBy === 'recent');

  const handleSelectChart = (nextChart: string) => {
    setChart(nextChart);
    setCommittedQuery('');
    setQuery('');
    let nextYear = year;
    if (nextChart === 'ranking' && nextYear && Number(nextYear) > currentYear) {
      setYear('');
      nextYear = '';
    }
    // Keep cross-view stale mutually exclusive selections in sync with rendered dropdowns
    if (nextYear && (period === 'week' || period === 'month')) setPeriod('all');
    if (nextYear && sortBy === 'recent') setSortBy(defaultSortBy);
    setPage(1);
  };

  const handleSelectYear = (nextYear: string) => {
    setYear(nextYear);
    if (nextYear) {
      if (period === 'week' || period === 'month') setPeriod('all');
      if (sortBy === 'recent') setSortBy(defaultSortBy);
    }
    setPage(1);
  };

  const handleSelectPeriod = (nextPeriod: string) => {
    setPeriod(nextPeriod);
    setPage(1);
  };

  const handleSelectSort = (nextSort: string) => {
    setSortBy(nextSort);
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

  const periodOptions = useMemo(() => {
    const raw = filtersMeta?.periods || DEFAULT_PERIODS;
    const ordered = [
      ...raw.filter(p => p.id === 'all'),
      ...raw.filter(p => p.id !== 'all'),
    ];
    // When a specific year is chosen, hide incompatible rolling week/month options
    const compatible = year
      ? ordered.filter(p => p.id !== 'week' && p.id !== 'month')
      : ordered;
    return compatible.map(p => ({
      value: p.id,
      label: p.id === 'year' && year ? `${year} 年度榜` : (p.name.endsWith('榜') ? p.name : `${p.name}榜`),
    }));
  }, [filtersMeta, year]);

  const sortOptions = useMemo(() => {
    const raw = filtersMeta?.sorts || [];
    // When a specific year is chosen, hide incompatible 'recent' (近期上映) sort option
    const compatible = year ? raw.filter(s => s.id !== 'recent') : raw;
    return compatible.map(s => ({ value: s.id, label: s.name }));
  }, [filtersMeta, year]);

  const pageOptions = useMemo(
    () =>
      Array.from({ length: Math.max(1, totalPages) }, (_, i) => ({
        value: String(i + 1),
        label: `PAGE ${i + 1} / ${Math.max(1, totalPages)}`,
      })),
    [totalPages],
  );

  // Sub-tabs: 分类发现 | 我的库存 (optional) | 我的订阅 | 正在下载
  const subTabOptions = useMemo(() => {
    const subCnt = subsList.length || summary?.sub_total || ((summary?.sub_active ?? 0) + (summary?.sub_completed ?? 0) + (summary?.sub_stalled ?? 0));
    const stalledCnt = summary?.sub_stalled ?? 0;
    const opts: Array<{ id: SubTab; label: string; badge: string; warn?: boolean }> = [
      { id: 'discover', label: '分类发现', badge: '' },
    ];
    if (inventoryMonitorEnabled) {
      opts.push({
        id: 'inventory',
        label: '我的库存',
        badge:
          summary && typeof summary.inventory_total === 'number' && summary.inventory_total > 0
            ? String(summary.inventory_total)
            : '',
      });
    }
    opts.push({
      id: 'subs',
      label: '我的订阅',
      badge: subCnt > 0 ? String(subCnt) : '',
      warn: stalledCnt > 0,
    });
    opts.push({
      id: 'downloads',
      label: '正在下载',
      badge: dlSummary && dlSummary.open > 0 ? String(dlSummary.open) : '',
      warn: Boolean(dlSummary && dlSummary.warning > 0),
    });
    return opts;
  }, [summary, subsList.length, inventoryMonitorEnabled, dlSummary]);

  const isSeasonalView = mediaType === 'anime' && chart === 'seasonal' && !committedQuery;

  const activeCalendarGroup = useMemo(
    () => calendar.find(g => g.weekday_id === selectedWeekday) || null,
    [calendar, selectedWeekday],
  );

  const seasonalCountDisplay = summary ? (summary.seasonal_total ?? 0) : '—';
  const activeYearOptions = chart === 'ranking' ? rankingYearOptions : discoverYearOptions;
  const activeTaskCnt = (summary?.downloading ?? 0) + (summary?.pending_organize ?? 0);
  const failedOrManualCnt = summary?.failed_manual ?? summary?.pending_organize ?? 0;

  return (
    <section className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner kicker={meta.kicker} title={meta.title} desc={meta.subtitle} />

      {/* 4-cell Semantic 3-Color Endfield KPI Cards */}
      {mediaType === 'movie' ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('subs')}>
            <KpiCard label="SUBSCRIPTIONS // 电影订阅" value={summary ? summary.sub_active : '—'} sub="持续监控出源的新片数" tone="default" />
          </div>
          {inventoryMonitorEnabled ? (
            <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('inventory')}>
              <KpiCard
                label="INVENTORY // 我的库存"
                value={summary ? (summary.inventory_total ?? '—') : '—'}
                sub={summary ? (summary.inventory_bound ? '媒体库已收录条目' : '尚未绑定媒体库，点此查看') : '正在同步库存状态'}
                tone="default"
              />
            </div>
          ) : (
            <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('downloads')}>
              <KpiCard label="ORGANIZED // 累计入库" value={summary ? summary.organized : '—'} sub="已按电影模板迁移入库" tone="default" />
            </div>
          )}
          <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('downloads')}>
            <KpiCard
              label="DOWNLOADING // 正在下载"
              value={dlSummary ? dlSummary.open : summary ? activeTaskCnt : '—'}
              sub="点击查看下载与异常重试"
              tone={failedOrManualCnt > 0 || (dlSummary?.warning ?? 0) > 0 ? 'danger' : 'default'}
            />
          </div>
          <KpiCard label="INDEXERS // 可用索引" value={summary ? summary.indexers : '—'} sub="已启用且覆盖电影分类" tone="default" />
        </div>
      ) : mediaType === 'tv' ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('subs')}>
            <KpiCard
              label="ACTIVE SUBS // 活跃订阅"
              value={summary ? summary.sub_active : '—'}
              sub={summary ? `已完结 ${summary.sub_completed} · 停更 ${summary.sub_stalled}` : '正在同步订阅状态'}
              tone={(summary?.sub_stalled ?? 0) > 0 ? 'danger' : 'default'}
            />
          </div>
          {inventoryMonitorEnabled ? (
            <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('inventory')}>
              <KpiCard
                label="INVENTORY // 我的库存"
                value={summary ? (summary.inventory_total ?? '—') : '—'}
                sub="媒体库已收录剧集"
                tone="default"
              />
            </div>
          ) : (
            <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('downloads')}>
              <KpiCard
                label="ORGANIZED // 累计入库"
                value={summary ? summary.organized : '—'}
                sub="已按剧集模板迁移入库"
                tone="default"
              />
            </div>
          )}
          <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('downloads')}>
            <KpiCard
              label="DOWNLOADING // 正在下载"
              value={dlSummary ? dlSummary.open : summary ? activeTaskCnt : '—'}
              sub="点击查看下载与入库日志"
              tone={failedOrManualCnt > 0 || (dlSummary?.warning ?? 0) > 0 ? 'danger' : 'default'}
            />
          </div>
          <KpiCard
            label="INDEXERS // 可用索引"
            value={summary ? summary.indexers : '—'}
            sub="已启用且覆盖剧集分类"
            tone="default"
          />
        </div>
      ) : (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('subs')}>
            <KpiCard
              label="ACTIVE SUBS // 活跃订阅"
              value={summary ? summary.sub_active : '—'}
              sub={summary ? `当季新番 ${seasonalCountDisplay} · 停更 ${summary.sub_stalled}` : '正在同步订阅状态'}
              tone={(summary?.sub_stalled ?? 0) > 0 ? 'danger' : 'default'}
            />
          </div>
          {inventoryMonitorEnabled ? (
            <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('inventory')}>
              <KpiCard
                label="INVENTORY // 我的库存"
                value={summary ? (summary.inventory_total ?? '—') : '—'}
                sub="媒体库已收录动画"
                tone="default"
              />
            </div>
          ) : (
            <div
              className="cursor-pointer ef-pressable"
              onClick={() => {
                setSubTab('discover');
                setChart('seasonal');
                setCommittedQuery('');
                setQuery('');
              }}
            >
              <KpiCard
                label="SEASONAL // 当季新番"
                value={seasonalCountDisplay}
                sub="点击查看当季放送表"
                tone="default"
              />
            </div>
          )}
          <div className="cursor-pointer ef-pressable" onClick={() => setSubTab('downloads')}>
            <KpiCard
              label="DOWNLOADING // 正在下载"
              value={dlSummary ? dlSummary.open : summary ? activeTaskCnt : '—'}
              sub="点击查看下载与入库日志"
              tone={failedOrManualCnt > 0 || (dlSummary?.warning ?? 0) > 0 ? 'danger' : 'default'}
            />
          </div>
          <KpiCard
            label="INDEXERS // 可用索引"
            value={summary ? summary.indexers : '—'}
            sub={
              summary
                ? `TV ${summary.anime_kinds.tv} · 剧场 ${summary.anime_kinds.movie} · OVA ${summary.anime_kinds.ova}`
                : '正在同步状态'
            }
            tone="default"
          />
        </div>
      )}

      {/* VoiceHub-style Compact Square Chip Navigation Bar */}
      <div className="bg-[var(--surface)] border border-[var(--border)] px-3 py-2.5 flex items-center justify-between gap-2.5 flex-wrap">
        <div className="flex items-center gap-1.5 flex-wrap" role="tablist" aria-label="视图切换">
          {subTabOptions.map(tab => {
            const active = subTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSubTab(tab.id)}
                className={viewChipCls(active)}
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
      </div>

      {/* SubView 1: Discover */}
      {subTab === 'discover' && (
        <div className="cm-anim-view">
          <Panel
            className="cm-panel"
            idx="01"
            title={isSeasonalView ? 'SEASONAL // 当季新番' : 'DISCOVER // 分类发现'}
            tag={
              isSeasonalView
                ? undefined
                : committedQuery
                  ? `QUERY: ${committedQuery}`
                  : browseLayout === 'waterfall'
                    ? `LOADED ${items.length}/${totalResults || items.length}`
                    : `PAGE ${page}/${totalPages}`
            }
            headRight={
              isSeasonalView ? (
                <Button size="sm" variant="topbar" disabled={calLoading} onClick={() => void loadCalendar()}>
                  ↻ 刷新放送表
                </Button>
              ) : undefined
            }
          >
            <div className="flex flex-col gap-3.5">
              {/* Row 1: Shared SearchBar (36px) stretched flush against Row-1 mode buttons (36px) */}
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <SearchBar
                  value={query}
                  onChange={setQuery}
                  onClear={() => {
                    setQuery('');
                    setCommittedQuery('');
                    setPage(1);
                  }}
                  onEnter={() => {
                    setCommittedQuery(query.trim());
                    setPage(1);
                  }}
                  placeholder="按片名搜索"
                />

                <div className="flex items-center gap-1.5 flex-wrap shrink-0">
                  {chartOptions.map(c => (
                    <button
                      key={c.value}
                      type="button"
                      onClick={() => handleSelectChart(c.value)}
                      className={row1ChipCls(chart === c.value && !committedQuery)}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Row 2: Filter dropdowns + UNOWNED left-aligned, 重置筛选 flush-right (matches VOICE HUB) */}
              {!isSeasonalView && (
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border)]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {!committedQuery && (
                      <>
                        {mediaType === 'anime' ? (
                          <>
                            <Dropdown
                              size="sm"
                              active={Boolean(animeKind)}
                              options={(filtersMeta?.kinds || [{ id: '', name: '全部类型' }]).map(k => ({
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
                            {filtersMeta?.genres && filtersMeta.genres.length > 0 ? (
                              <Dropdown
                                size="sm"
                                active={Boolean(genre)}
                                options={filtersMeta.genres.map(g => ({
                                  value: g.id,
                                  label: g.name,
                                }))}
                                value={genre}
                                onChange={v => {
                                  setGenre(v);
                                  setPage(1);
                                }}
                              />
                            ) : (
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
                            )}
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

                        {!hideYearControl && (
                          <Dropdown
                            size="sm"
                            active={Boolean(year)}
                            options={activeYearOptions}
                            value={year}
                            onChange={handleSelectYear}
                          />
                        )}

                        {chart === 'ranking' ? (
                          <Dropdown
                            size="sm"
                            active={period !== 'all'}
                            options={periodOptions}
                            value={period}
                            onChange={handleSelectPeriod}
                          />
                        ) : (
                          <Dropdown
                            size="sm"
                            options={sortOptions}
                            value={sortBy}
                            onChange={handleSelectSort}
                          />
                        )}
                      </>
                    )}

                    <button
                      type="button"
                      title="隐藏已入库及已订阅的作品"
                      onClick={() => setHideInLib(v => !v)}
                      className={`ef-mono ${row2ChipCls(hideInLib)}`}
                    >
                      UNOWNED
                    </button>
                  </div>

                  <Button size="sm" variant="outline" className="ml-auto shrink-0 h-[32px] !px-2.5 text-[12px]" onClick={resetFilters}>
                    重置筛选
                  </Button>
                </div>
              )}

              {/* Seasonal Anime weekday selector bar (Mon-Sun only) */}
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
                          className={row2ChipCls(active)}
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
                      title="隐藏已入库及已订阅的作品"
                      onClick={() => setHideInLib(v => !v)}
                      className={`ef-mono ${row2ChipCls(hideInLib)} ml-1`}
                    >
                      UNOWNED
                    </button>
                  </div>
                </div>
              )}

              {/* Content Area */}
              <div
                key={isSeasonalView ? `seasonal-${selectedWeekday}` : `chart-${chart}`}
                className="cm-anim-view"
              >
              {isSeasonalView ? (() => {
                const calItems = activeCalendarGroup
                  ? activeCalendarGroup.items.filter(it => {
                      if (hideInLib && (it.in_library || isItemSubscribed(it))) return false;
                      return true;
                    })
                  : [];
                if (calLoading && !activeCalendarGroup) {
                  return (
                    <div className="min-h-[380px] grid place-items-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">
                      正在拉取当季新番放送表...
                    </div>
                  );
                }
                if (!activeCalendarGroup || activeCalendarGroup.items.length === 0) {
                  return (
                    <div className="min-h-[260px] grid place-items-center text-[13px] text-[var(--text-3)]">
                      当日暂无新番放送数据。
                    </div>
                  );
                }
                if (calItems.length === 0) {
                  return (
                    <div className="min-h-[220px] grid place-items-center text-[13px] text-[var(--text-3)] border border-[var(--border)] bg-[var(--surface-2)]">
                      当日新番均已满足筛选过滤条件。
                    </div>
                  );
                }
                return (
                  <div className={`cm-poster-grid density-${cardDensity} transition-opacity duration-150 ${calLoading ? 'opacity-55 pointer-events-none' : ''}`}>
                    {calItems.map(it => (
                      <MediaCard
                        key={`cal-${activeCalendarGroup.weekday_id}-${it.bgm_id}`}
                        item={it}
                        subscribed={isItemSubscribed(it)}
                        onSelect={handleSelectItem}
                      />
                    ))}
                  </div>
                );
              })() : loading && items.length === 0 ? (
                <div className="min-h-[420px] grid place-items-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">
                  正在加载影视目录...
                </div>
              ) : loadErr && items.length === 0 ? (
                <div className="min-h-[260px] py-10 px-4 text-center flex flex-col items-center justify-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
                  <div className="ef-telemetry err max-w-[520px]">{loadErr}</div>
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="accent" onClick={onGoSettings}>
                      前往系统设置
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => void loadDiscover(true)}>
                      ↻ 重试
                    </Button>
                  </div>
                </div>
              ) : items.length === 0 ? (
                <div className="min-h-[240px] py-12 px-4 text-center flex items-center justify-center border border-[var(--border)] bg-[var(--surface-2)]">
                  <div className="text-[13px] text-[var(--text-3)]">{meta.emptyHint}</div>
                </div>
              ) : (() => {
                const visibleItems = hideInLib
                  ? items.filter(it => !it.in_library && !isItemSubscribed(it))
                  : items;
                return (
                <>
                  {visibleItems.length === 0 ? (
                    <div className="min-h-[220px] py-10 px-4 text-center flex items-center justify-center border border-[var(--border)] bg-[var(--surface-2)]">
                      <div className="text-[13px] text-[var(--text-3)]">本页作品均已入库或已订阅，可翻看下一页。</div>
                    </div>
                  ) : (
                    <div className={`cm-poster-grid density-${cardDensity} transition-opacity duration-150 ${loading ? 'opacity-55 pointer-events-none' : ''}`}>
                      {visibleItems.map(it => (
                        <MediaCard
                          key={`${it.source}-${it.tmdb_id || it.bgm_id}`}
                          item={it}
                          subscribed={isItemSubscribed(it)}
                          onSelect={handleSelectItem}
                        />
                      ))}
                    </div>
                  )}

                  {/* Waterfall Sentinel OR VOICE HUB Unified Centered Pagination */}
                  {browseLayout === 'waterfall' ? (
                    <div className="mt-2 pt-3 border-t border-[var(--border)] flex flex-col items-center gap-2">
                      {loadErr ? (
                        <>
                          <div className="ef-telemetry err max-w-[520px]">{loadErr}</div>
                          <Button size="sm" variant="outline" onClick={() => void loadDiscover(true)}>
                            ↻ 重试
                          </Button>
                        </>
                      ) : page < totalPages ? (
                        <>
                          <div
                            ref={sentinelRef}
                            className="text-center py-2 ef-mono text-[12px] text-[var(--text-3)]"
                          >
                            {loadingMore
                              ? `正在追加加载下一批 (${items.length} / ${totalResults || items.length})...`
                              : `已加载 ${items.length} / ${totalResults || items.length} 部，下滑继续加载...`}
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={loadingMore}
                            onClick={requestNextPage}
                          >
                            {loadingMore ? '加载中...' : '加载更多'}
                          </Button>
                        </>
                      ) : (
                        <span className="ef-mono text-[11.5px] font-bold text-[var(--text-3)] py-1.5">
                          END // 已展示全部 {items.length} 部作品
                        </span>
                      )}
                    </div>
                  ) : (
                    <div className="flex items-center justify-center gap-2 mt-2 pt-3 border-t border-[var(--border)]">
                      {totalPages <= 1 ? (
                        <span className="ef-mono text-[12px] font-extrabold px-3.5 py-1.5 bg-[var(--surface-2)] border border-[var(--border-strong)] text-[var(--text)]">
                          PAGE 1 / 1 · {totalResults || items.length} 部
                        </span>
                      ) : (
                        <>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={page <= 1}
                            onClick={() => {
                              setPage(p => Math.max(1, p - 1));
                              window.scrollTo(0, 0);
                            }}
                          >
                            ← 上一页
                          </Button>
                          <div className="min-w-[144px]">
                            <Dropdown
                              size="sm"
                              options={pageOptions}
                              value={String(page)}
                              alignCenter
                              onChange={v => {
                                setPage(Number(v));
                                window.scrollTo(0, 0);
                              }}
                            />
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={page >= totalPages}
                            onClick={() => {
                              setPage(p => Math.min(totalPages, p + 1));
                              window.scrollTo(0, 0);
                            }}
                          >
                            下一页 →
                          </Button>
                        </>
                      )}
                    </div>
                  )}
                </>
                );
              })()}
              </div>
            </div>
          </Panel>
        </div>
      )}

      {/* SubView 2: Unified Subscriptions (Movie + TV + Anime) */}
      {subTab === 'subs' && (
        <div className="cm-anim-view">
          <SubscriptionsPanel
            mediaType={mediaType}
            cardDensity={cardDensity}
            refreshSignal={refreshTick}
            initialSubs={subsList}
            onChanged={bumpRefresh}
            onQuickSearch={handleQuickSearchFromSub}
          />
        </div>
      )}

      {/* SubView 3: Media Library Inventory (optional via settings toggle) */}
      {subTab === 'inventory' && inventoryMonitorEnabled && (
        <div className="cm-anim-view">
          <InventoryPanel
            mediaType={mediaType}
            cardDensity={cardDensity}
            pageSize={pageSize}
            onGoSettings={onGoSettings}
            onSelectItem={handleSelectItem}
          />
        </div>
      )}

      {/* SubView 4: Live Downloads & Organizer Monitor */}
      {subTab === 'downloads' && (
        <div className="cm-anim-view">
          <DownloadsPanel
            mediaType={mediaType}
            refreshSignal={refreshTick}
            onChanged={() => {
              void loadSummary();
            }}
          />
        </div>
      )}

      <MediaDetailModal
        open={Boolean(selectedItem)}
        item={selectedItem}
        initialSeason={selectedSeason}
        existingSubs={subsList}
        onClose={() => {
          setSelectedItem(null);
          setSelectedSeason(undefined);
        }}
        onTaskCreated={() => {
          bumpRefresh();
        }}
        onSubscribed={() => {
          bumpRefresh();
        }}
      />
    </section>
  );
}
