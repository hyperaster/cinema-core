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
    subtitle: '通过 TMDB 分类筛选与榜单发现影片，一键检索电影索引并推送下载与统一整理入库。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  tv: {
    kicker: 'CHANNEL 02 // SERIES',
    title: 'SERIES // 剧集频道',
    subtitle: '支持电视剧分类榜单发现、选季/整季下载入库，以及追剧订阅与疑似停更监控。',
    emptyHint: '请先在系统设置中配置 TMDB API KEY，或调整当前筛选条件。',
  },
  anime: {
    kicker: 'CHANNEL 03 // ANIME',
    title: 'ANIME // 动画频道',
    subtitle: '整合 BANGUMI 当季新番表与分类榜单，区分 TV、剧场版与 OVA 独立命名整理入库。',
    emptyHint: '暂无匹配动画作品，请尝试切换筛选条件或关键词。',
  },
};

type SubTab = 'discover' | 'calendar' | 'subs' | 'tasks';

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

export function MediaChannelPage({ mediaType, onGoSettings }: MediaChannelPageProps) {
  const { toast } = useToast();
  const meta = CHANNEL_META[mediaType];

  const [subTab, setSubTab] = useState<SubTab>('discover');
  const [summary, setSummary] = useState<MediaKpiSummary | null>(null);
  const [taskRefresh, setTaskRefresh] = useState(0);

  // Discover state
  const [chart, setChart] = useState('discover');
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

  // Calendar state (anime only)
  const [calendar, setCalendar] = useState<AnimeCalendarGroup[]>([]);
  const [calTotal, setCalTotal] = useState(0);
  const [calLoading, setCalLoading] = useState(false);

  // Detail modal & subscription modal
  const [selectedItem, setSelectedItem] = useState<MediaItem | null>(null);
  const [detailPackMode, setDetailPackMode] = useState(false);
  const [subSeedItem, setSubSeedItem] = useState<MediaItem | null>(null);
  const [subbedKeys, setSubbedKeys] = useState<Set<string>>(new Set());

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
    setLoading(true);
    setLoadErr('');
    try {
      const res = await cinemaApi.discoverMedia(mediaType, {
        chart,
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
  }, [mediaType, chart, committedQuery, genre, region, tag, animeKind, year, minRating, sortBy, page]);

  const loadCalendar = useCallback(async () => {
    if (mediaType !== 'anime') return;
    setCalLoading(true);
    try {
      const res = await cinemaApi.animeCalendar();
      setCalendar(res.groups);
      setCalTotal(res.total);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setCalLoading(false);
    }
  }, [mediaType, toast]);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary, taskRefresh]);

  useEffect(() => {
    if (subTab === 'discover') void loadDiscover();
    if (subTab === 'calendar' && mediaType === 'anime' && calendar.length === 0) {
      void loadCalendar();
    }
  }, [subTab, loadDiscover, loadCalendar, mediaType, calendar.length]);

  useEffect(() => {
    if (mediaType === 'anime' && calTotal === 0) {
      cinemaApi
        .animeCalendar()
        .then(res => {
          setCalendar(res.groups);
          setCalTotal(res.total);
        })
        .catch(() => {});
    }
  }, [mediaType, calTotal]);

  const resetFilters = () => {
    setChart('discover');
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
      { id: 'calendar' as SubTab, label: '当季新番', badge: calTotal > 0 ? String(calTotal) : '' },
      { id: 'subs' as SubTab, label: '我的追番', badge: subCnt > 0 ? String(subCnt) : '', warn: stalledCnt > 0 },
      { id: 'tasks' as SubTab, label: '下载整理', badge: taskCnt > 0 ? String(taskCnt) : '' },
    ];
  }, [mediaType, summary, calTotal]);

  const [manualSubOpen, setManualSubOpen] = useState(false);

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
            <KpiCard label="ORGANIZED // 累计入库" value={summary?.organized ?? 0} sub="已按电影模板整理完成" accentGreen />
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
          <div className="cursor-pointer" onClick={() => setSubTab('calendar')}>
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

      {/* Full-width Endfield View Tab Strip positioned directly above the active content Panel */}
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

      {/* SubView 1: Discover & Charts */}
      {subTab === 'discover' && (
        <Panel
          idx="01"
          title="DISCOVER // 分类筛选与榜单"
          tag={committedQuery ? `QUERY: ${committedQuery}` : `PAGE ${page}/${totalPages}`}
        >
          <div className="flex flex-col gap-3.5">
            {/* Search + Charts row */}
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              <OptionGroup
                options={(filtersMeta?.charts || [{ id: 'discover', name: '分类筛选' }]).map(c => ({
                  value: c.id,
                  label: c.name,
                }))}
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

            {/* Multi-dimensional filter bar */}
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

            {/* Grid Results / 3-state Empty Views */}
            {loading ? (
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

      {/* SubView 2: Seasonal Anime Calendar (Anime only) */}
      {subTab === 'calendar' && mediaType === 'anime' && (
        <Panel
          idx="02"
          title="SEASONAL // 当季新番放送表"
          tag={`${calTotal} TITLES`}
          headRight={
            <Button size="sm" variant="topbar" disabled={calLoading} onClick={() => void loadCalendar()}>
              ↻ 刷新放送表
            </Button>
          }
        >
          {calLoading ? (
            <div className="py-12 text-center ef-mono text-[12px] text-[var(--text-3)]">
              正在拉取 BANGUMI 当季放送表...
            </div>
          ) : calendar.length === 0 ? (
            <div className="py-10 text-center text-[13px] text-[var(--text-3)]">暂无当季放送数据。</div>
          ) : (
            <div className="flex flex-col gap-5">
              {calendar.map(day => (
                <div key={day.weekday_id} className="flex flex-col gap-2.5">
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
          )}
        </Panel>
      )}

      {/* SubView 3: Subscriptions & Stalled Monitor */}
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

      {/* SubView 4: Bound Download & Organize Tasks */}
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
