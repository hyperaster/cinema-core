import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { cinemaApi, posterProxyUrl } from '../../api/client';
import type {
  IndexerSearchStat,
  MediaItem,
  SubgroupTorrentGroup,
  SubscriptionItem,
  TorrentResult,
} from '../../api/types';
import { useScrollLock } from '../../hooks/useScrollLock';
import { Button, Dropdown, SearchBar, useToast } from '../endfield';

interface MediaDetailModalProps {
  open: boolean;
  item: MediaItem | null;
  initialSeason?: number;
  existingSubs?: SubscriptionItem[];
  /** Suppress ESC dismiss while a higher-level modal/dialog (e.g. SubscriptionModal) is open. */
  hasOverlayAbove?: boolean;
  onClose: () => void;
  onTaskCreated: () => void;
  onSubscribed?: () => void;
}

function fmtSize(bytes: number): string {
  // Ignore invalid/placeholder sizes (< 1MB) so '0 KB' never appears
  if (!bytes || bytes < 1024 * 1024) return '';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  return `${(bytes / 1024 ** 2).toFixed(0)} MB`;
}

function normTitleKey(v: string): string {
  return String(v || '').trim().toLowerCase().replace(/[\s·‧・•]+/g, '·');
}

function torrentKey(tor: TorrentResult): string {
  return tor.info_hash || tor.download_url || tor.magnet_url || tor.title;
}

type ResFilter = '' | '2160P' | '1080P';
type FeatFilter = '' | 'zh' | 'remux' | 'chs' | 'cht' | 'pack';

function matchesTorrentFilters(tor: TorrentResult, resFilter: ResFilter, featFilter: FeatFilter): boolean {
  const titleUp = (tor.title || '').toUpperCase();
  if (resFilter === '2160P') {
    if ((tor.resolution || '').toUpperCase() !== '2160P' && !/\b(2160P|4K|UHD)\b/.test(titleUp)) return false;
  } else if (resFilter === '1080P') {
    if ((tor.resolution || '').toUpperCase() !== '1080P' && !/\b1080P\b/.test(titleUp)) return false;
  }
  if (featFilter === 'zh') {
    if (!/(中字|中英|双语|雙語|简中|繁中|简体|繁体|簡體|繁體|CHS|CHT|ZH|CHINESE|国语|國語|粤语)/i.test(tor.title || '')) {
      return false;
    }
  } else if (featFilter === 'remux') {
    if (!/\bREMUX\b/i.test(tor.title || '')) return false;
  } else if (featFilter === 'chs') {
    if (!/(简|簡|CHS|GB|SC\b|简日|简繁|双语)/i.test(tor.title || '')) return false;
  } else if (featFilter === 'cht') {
    if (!/(繁|CHT|BIG5|TC\b|繁日|简繁|雙語)/i.test(tor.title || '')) return false;
  } else if (featFilter === 'pack') {
    if (!tor.is_pack) return false;
  }
  return true;
}

const filterChipCls = (active: boolean) =>
  `ef-pressable ef-mono px-2 py-0.5 text-[11px] font-bold border cursor-pointer transition-colors ${
    active
      ? 'ef-active-accent bg-[var(--accent-ui)] border-[var(--accent-ui)] text-[var(--accent-ui-ink)]'
      : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text-2)] hover:text-[var(--text)] hover:border-[var(--text-2)]'
  }`;

export function MediaDetailModal({
  open,
  item,
  initialSeason,
  existingSubs = [],
  hasOverlayAbove = false,
  onClose,
  onTaskCreated,
  onSubscribed,
}: MediaDetailModalProps) {
  const { toast } = useToast();
  const [detail, setDetail] = useState<MediaItem | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [season, setSeason] = useState(initialSeason || 1);

  const [searching, setSearching] = useState(false);
  const [torrents, setTorrents] = useState<TorrentResult[]>([]);
  const [groups, setGroups] = useState<SubgroupTorrentGroup[]>([]);
  const [searchNote, setSearchNote] = useState('');
  const [searchStats, setSearchStats] = useState<IndexerSearchStat[]>([]);
  const [searchQueries, setSearchQueries] = useState<string[]>([]);
  const [showDiag, setShowDiag] = useState(false);
  const [customQuery, setCustomQuery] = useState('');
  const [pushingKeys, setPushingKeys] = useState<Set<string>>(new Set());
  const [pushedKeys, setPushedKeys] = useState<Set<string>>(new Set());
  const [subbingGroups, setSubbingGroups] = useState<Set<string>>(new Set());
  const [subbingMovie, setSubbingMovie] = useState(false);
  const [localSubbedGroups, setLocalSubbedGroups] = useState<Set<string>>(new Set());
  const [localMovieSubbed, setLocalMovieSubbed] = useState(false);
  const [resFilter, setResFilter] = useState<ResFilter>('');
  const [featFilter, setFeatFilter] = useState<FeatFilter>('');
  const [targetPreview, setTargetPreview] = useState('');
  const [posterErr, setPosterErr] = useState(false);
  const [compact, setCompact] = useState(false);
  const searchAbortRef = useRef<AbortController | null>(null);
  const searchSeqRef = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const compactRef = useRef(false);
  const compactLockRef = useRef(0);
  const compactRafRef = useRef(0);
  const lastScrollTopRef = useRef(0);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const setCompactState = useCallback((next: boolean) => {
    compactRef.current = next;
    setCompact(next);
  }, []);

  const itemId = item ? (item.source === 'bangumi' ? item.bgm_id : item.tmdb_id) : '';
  const itemMediaType = item?.media_type ?? 'movie';
  const itemSource = item?.source ?? 'tmdb';
  const itemAnimeKind = item?.anime_kind ?? '';

  useEffect(() => {
    if (!open || !item) return;
    searchSeqRef.current += 1;
    searchAbortRef.current?.abort();
    searchAbortRef.current = null;
    setSearching(false);
    setLoadingDetail(false);
    setDetail(item);
    setTorrents([]);
    setGroups([]);
    setSearchNote('');
    setSearchStats([]);
    setSearchQueries([]);
    setShowDiag(false);
    setCustomQuery('');
    setSeason(initialSeason && initialSeason > 0 ? initialSeason : (item.seasons?.[0]?.season_number || 1));
    setPushingKeys(new Set());
    setPushedKeys(new Set());
    setSubbingGroups(new Set());
    setSubbingMovie(false);
    setLocalSubbedGroups(new Set());
    setLocalMovieSubbed(false);
    setResFilter('');
    setFeatFilter('');
    setTargetPreview('');
    setPosterErr(false);
    if (compactRafRef.current) {
      cancelAnimationFrame(compactRafRef.current);
      compactRafRef.current = 0;
    }
    setCompactState(false);
    compactLockRef.current = 0;
    lastScrollTopRef.current = 0;
    if (scrollRef.current) scrollRef.current.scrollTop = 0;

    if (!itemId) return;
    let cancelled = false;
    setLoadingDetail(true);
    cinemaApi
      .mediaDetail(itemMediaType, itemId, itemSource, itemAnimeKind)
      .then(res => {
        if (cancelled) return;
        setDetail({
          ...res.item,
          season_episode_count:
            res.item.season_episode_count ?? item.season_episode_count,
          season_episode_offset:
            res.item.season_episode_offset ?? item.season_episode_offset,
        });
        if (!initialSeason && res.item.seasons && res.item.seasons.length > 0) {
          setSeason(res.item.seasons[0].season_number || 1);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
      searchSeqRef.current += 1;
      searchAbortRef.current?.abort();
      searchAbortRef.current = null;
    };
  }, [
    open,
    itemId,
    itemMediaType,
    itemSource,
    itemAnimeKind,
    initialSeason,
    item?.season_episode_count,
    item?.season_episode_offset,
  ]);

  const detailMatchesItem = (d: MediaItem | null, it: MediaItem | null) => {
    if (!d || !it || d.media_type !== it.media_type) return false;
    const dbgm = String(d.bgm_id || '').trim();
    const ibgm = String(it.bgm_id || '').trim();
    if (dbgm && ibgm) return dbgm === ibgm;
    const dtmdb = String(d.tmdb_id || '').trim();
    const itmdb = String(it.tmdb_id || '').trim();
    if (dtmdb && itmdb) return dtmdb === itmdb;
    return d.title === it.title;
  };
  const activeItem = detailMatchesItem(detail, item) ? detail : item;
  useScrollLock(open && Boolean(activeItem));

  // Escape key closes the detail page only when no higher-level modal/dialog is above it.
  useEffect(() => {
    if (!open || !activeItem || hasOverlayAbove) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, activeItem, hasOverlayAbove]);

  // Mobile scroll-collapse with 360ms hysteresis lock (aligned with ReaderHub BookDetailPage).
  const handleBodyScroll = () => {
    if (compactRafRef.current) return;
    compactRafRef.current = requestAnimationFrame(() => {
      compactRafRef.current = 0;
      const el = scrollRef.current;
      if (!el || window.innerWidth > 900) {
        if (compactRef.current) setCompactState(false);
        return;
      }
      const y = el.scrollTop;
      const prevY = lastScrollTopRef.current;
      lastScrollTopRef.current = y;
      const now = Date.now();
      if (now < compactLockRef.current) return;
      const hasOverflow = el.scrollHeight - el.clientHeight > 72;
      if (y > 32 && hasOverflow && !compactRef.current) {
        setCompactState(true);
        compactLockRef.current = now + 360;
      } else if (y <= 2 && compactRef.current && y < prevY) {
        setCompactState(false);
        compactLockRef.current = now + 360;
      }
    });
  };

  const autoAnimeKind = activeItem?.media_type === 'anime' ? (activeItem.anime_kind || 'tv') : '';
  const isSingleFilm =
    activeItem?.media_type === 'movie' ||
    (activeItem?.media_type === 'anime' && autoAnimeKind === 'movie');

  const activeSeasonInfo = useMemo(
    () => activeItem?.seasons?.find(s => s.season_number === season),
    [activeItem?.seasons, season],
  );
  const effectiveYear =
    !isSingleFilm && activeSeasonInfo?.air_date && /^\d{4}/.test(activeSeasonInfo.air_date)
      ? activeSeasonInfo.air_date.slice(0, 4)
      : activeItem?.year || '';

  // Live server-rendered target library path preview
  const previewTitle = activeItem?.title || '';
  const previewOrig = activeItem?.original_title || previewTitle;
  const previewTmdb = activeItem?.tmdb_id || '';
  const previewBgm = activeItem?.bgm_id || '';
  const previewMediaType = activeItem?.media_type || 'movie';

  useEffect(() => {
    if (!open || !previewTitle) return;
    let cancelled = false;
    cinemaApi
      .previewItemPath({
        media_type: previewMediaType,
        anime_kind: autoAnimeKind,
        title: previewTitle,
        original_title: previewOrig,
        year: effectiveYear,
        season,
        episode: 1,
        tmdb_id: previewTmdb,
        bgm_id: previewBgm,
      })
      .then(res => {
        if (!cancelled) setTargetPreview(res.path || '');
      })
      .catch(() => {
        if (!cancelled) setTargetPreview('');
      });
    return () => {
      cancelled = true;
    };
  }, [open, previewMediaType, autoAnimeKind, previewTitle, previewOrig, effectiveYear, season, previewTmdb, previewBgm]);

  useEffect(() => {
    setPosterErr(false);
  }, [activeItem?.poster_url, open]);

  // Keep ALL hooks strictly before any early return (fixes React #310 crash when clicking a poster!)
  const filteredTorrents = useMemo(() => {
    if (!resFilter && !featFilter) return torrents;
    return torrents.filter(t => matchesTorrentFilters(t, resFilter, featFilter));
  }, [torrents, resFilter, featFilter]);

  const filteredGroups = useMemo(() => {
    if (!resFilter && !featFilter) return groups;
    return groups
      .map(g => {
        const matched = g.items.filter(t => matchesTorrentFilters(t, resFilter, featFilter));
        return {
          ...g,
          items: matched,
          count: matched.length,
          episode_count: new Set(
            matched
              .filter(t => !t.is_pack && typeof t.episode === 'number' && t.episode > 0)
              .map(t => `${t.season ?? ''}:${t.episode}`),
          ).size,
          pack_count: matched.filter(t => t.is_pack).length,
          resolutions: Array.from(new Set(matched.map(t => t.resolution).filter(Boolean))),
        };
      })
      .filter(g => g.items.length > 0);
  }, [groups, resFilter, featFilter]);

  const seasonOptions = useMemo(() => {
    const seasons = activeItem?.seasons;
    const base =
      seasons && seasons.length > 0
        ? seasons.map(s => ({
            value: String(s.season_number),
            label: `${s.name}${s.episode_count > 0 ? ` (${s.episode_count} 集)` : ''}`,
          }))
        : [{ value: '1', label: '第 1 季' }];
    if (season > 0 && !base.some(o => o.value === String(season))) {
      base.push({ value: String(season), label: `第 ${season} 季` });
    }
    return base;
  }, [activeItem?.seasons, season]);

  const isMovieSubscribed = useMemo(() => {
    if (localMovieSubbed) return true;
    if (!activeItem || !isSingleFilm) return false;
    return existingSubs.some(s => {
      if (s.media_type !== activeItem.media_type) return false;
      if (
        activeItem.media_type === 'anime' &&
        activeItem.anime_kind &&
        s.anime_kind &&
        activeItem.anime_kind !== s.anime_kind
      ) {
        return false;
      }
      const itemBgm = String(activeItem.bgm_id || '').trim();
      const subBgm = String(s.bgm_id || '').trim();
      if (itemBgm && subBgm) return itemBgm === subBgm;
      const itemTmdb = String(activeItem.tmdb_id || '').trim();
      const subTmdb = String(s.tmdb_id || '').trim();
      if (itemTmdb && subTmdb) return itemTmdb === subTmdb;
      if (itemTmdb && !subTmdb) return false;
      const itemTitleKeys = [normTitleKey(activeItem.title), normTitleKey(activeItem.original_title)].filter(Boolean);
      const subTitleKeys = [normTitleKey(s.title), normTitleKey(s.original_title)].filter(Boolean);
      if (!itemTitleKeys.length || !itemTitleKeys.some(k => subTitleKeys.includes(k))) return false;
      const itemYear = String(activeItem.year || '').trim();
      const subYear = String(s.year || '').trim();
      return !itemYear || !subYear || itemYear === subYear;
    });
  }, [activeItem, existingSubs, localMovieSubbed, isSingleFilm]);

  const subscribedSubgroups = useMemo(() => {
    const out = new Set<string>(localSubbedGroups);
    if (!activeItem) return out;
    for (const s of existingSubs) {
      if (activeItem.media_type === 'anime' && activeItem.anime_kind && s.anime_kind && activeItem.anime_kind !== s.anime_kind) {
        continue;
      }
      const itemBgm = String(activeItem.bgm_id || '').trim();
      const subBgm = String(s.bgm_id || '').trim();
      const itemTmdb = String(activeItem.tmdb_id || '').trim();
      const subTmdb = String(s.tmdb_id || '').trim();
      let sameWork = false;
      if (itemBgm && subBgm) {
        sameWork = itemBgm === subBgm;
      } else if (itemTmdb && subTmdb) {
        sameWork = itemTmdb === subTmdb;
      } else {
        const itemTitleKeys = [normTitleKey(activeItem.title), normTitleKey(activeItem.original_title)].filter(Boolean);
        const subTitleKeys = [normTitleKey(s.title), normTitleKey(s.original_title)].filter(Boolean);
        sameWork = itemTitleKeys.some(k => subTitleKeys.includes(k));
      }
      if (sameWork && (Number(s.season) || 1) === season) {
        out.add(s.subgroup ? s.subgroup.toLowerCase() : '__other__');
      }
    }
    return out;
  }, [activeItem, existingSubs, season, localSubbedGroups]);

  const runSmartSearch = useCallback(async () => {
    if (!activeItem || loadingDetail) return;
    searchAbortRef.current?.abort();
    const ctrl = new AbortController();
    searchAbortRef.current = ctrl;
    const seq = ++searchSeqRef.current;
    const trimmedCustomQuery = customQuery.trim();
    setSearching(true);
    setSearchNote('');
    setSearchStats([]);
    setSearchQueries([]);
    try {
      const res = await cinemaApi.smartSearchMedia(
        {
          media_type: activeItem.media_type,
          title: activeItem.title,
          original_title: activeItem.original_title || activeItem.title,
          year: effectiveYear,
          season,
          anime_kind: autoAnimeKind,
          season_episode_count:
            activeSeasonInfo?.episode_count || activeItem.season_episode_count || activeItem.eps || 0,
          season_episode_offset:
            activeSeasonInfo?.episode_offset || activeItem.season_episode_offset || 0,
          english_title: activeItem.english_title || '',
          tmdb_id: activeItem.tmdb_id || '',
          imdb_id: activeItem.imdb_id || '',
          aliases: activeItem.aliases || [],
          bgm_id: activeItem.bgm_id || '',
          ...(trimmedCustomQuery ? { custom_query: trimmedCustomQuery } : {}),
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || seq !== searchSeqRef.current) return;
      setTorrents(res.results);
      setGroups(res.groups);
      setSearchStats(res.stats || []);
      setSearchQueries(res.queries || []);
      if (res.message) {
        setSearchNote(res.message);
      } else {
        const okCnt = res.stats.filter(s => s.ok).length;
        setSearchNote(
          `已自动检索 ${res.stats.length} 个索引源（${okCnt} 成功），命中 ${res.results.length} 条资源，聚合 ${res.groups.length} 个分组`,
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || seq !== searchSeqRef.current) return;
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      if (!ctrl.signal.aborted && seq === searchSeqRef.current) setSearching(false);
    }
  }, [activeItem, activeSeasonInfo, effectiveYear, season, autoAnimeKind, customQuery, loadingDetail, toast]);

  const handleDownload = async (tor: TorrentResult) => {
    if (!activeItem) return;
    const key = torrentKey(tor);
    setPushingKeys(prev => {
      const next = new Set(prev);
      next.add(key);
      return next;
    });
    try {
      await cinemaApi.createTask({
        media_type: activeItem.media_type,
        anime_kind: autoAnimeKind,
        tmdb_id: activeItem.tmdb_id,
        bgm_id: activeItem.bgm_id,
        title: activeItem.title,
        original_title: activeItem.original_title || activeItem.title,
        year: effectiveYear,
        poster_url: activeItem.poster_url,
        season: tor.season || season,
        episode: tor.episode || 0,
        episode_offset: tor.episode_offset || 0,
        is_season_pack: Boolean(tor.is_pack),
        indexer_id: tor.indexer_id,
        indexer_name: tor.indexer_name,
        torrent_name: tor.title,
        download_url: tor.download_url,
        magnet_url: tor.magnet_url,
        info_hash: tor.info_hash,
        size_bytes: tor.size_bytes,
      });
      setPushedKeys(prev => {
        const next = new Set(prev);
        next.add(key);
        return next;
      });
      toast(
        tor.episode && !tor.is_pack
          ? `已推送第 ${tor.episode} 集下载，完成后自动整理入库`
          : '已推送至下载器，完成后自动整理入库',
      );
      onTaskCreated();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setPushingKeys(prev => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  };

  const handleSubscribeMovie = async () => {
    if (!activeItem || !isSingleFilm) return;
    setSubbingMovie(true);
    try {
      await cinemaApi.createSubscription({
        media_type: activeItem.media_type,
        anime_kind: activeItem.media_type === 'anime' ? autoAnimeKind : '',
        tmdb_id: activeItem.tmdb_id,
        bgm_id: activeItem.bgm_id,
        title: activeItem.title,
        original_title: activeItem.original_title || activeItem.title,
        year: effectiveYear,
        poster_url: activeItem.poster_url,
        season: activeItem.media_type === 'anime' ? 1 : 0,
        total_episodes: 1,
        current_episode: 0,
        status: 'ongoing',
        enabled: true,
      });
      setLocalMovieSubbed(true);
      toast(
        `已添加${activeItem.media_type === 'anime' ? '剧场版' : '电影'}订阅「${activeItem.title}」，出源后将自动下载并推送 NTFY`,
      );
      onSubscribed?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSubbingMovie(false);
    }
  };

  const handleSubscribeSubgroup = async (grp: SubgroupTorrentGroup) => {
    if (!activeItem || isSingleFilm) return;
    const sg = grp.subgroup.trim();
    const key = sg.toLowerCase() || '__other__';
    setSubbingGroups(prev => {
      const next = new Set(prev);
      next.add(key);
      return next;
    });
    try {
      const totalEps =
        activeSeasonInfo?.episode_count || activeItem.season_episode_count || activeItem.eps || activeItem.number_of_episodes || 0;
      const indexerIds = Array.from(
        new Set(grp.items.map(x => x.indexer_id).filter(id => id > 0)),
      );
      await cinemaApi.createSubscription({
        media_type: activeItem.media_type,
        anime_kind: autoAnimeKind,
        tmdb_id: activeItem.tmdb_id,
        bgm_id: activeItem.bgm_id,
        title: activeItem.title,
        original_title: activeItem.original_title || activeItem.title,
        year: effectiveYear,
        poster_url: activeItem.poster_url,
        season,
        total_episodes: totalEps,
        current_episode: 0,
        episode_offset: grp.episode_offset || 0,
        status: 'ongoing',
        enabled: true,
        subgroup: sg,
        rss_url: grp.rss_url || '',
        indexer_ids: indexerIds,
      });
      setLocalSubbedGroups(prev => {
        const next = new Set(prev);
        next.add(key);
        return next;
      });
      toast(
        sg
          ? `已锁定字幕组「${sg}」开启第 ${season} 季订阅`
          : `已开启第 ${season} 季订阅`,
      );
      onSubscribed?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSubbingGroups(prev => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  };

  if (!open || !activeItem) return null;

  const autoKindTag =
    activeItem.media_type === 'anime'
      ? autoAnimeKind === 'movie'
        ? '剧场版'
        : autoAnimeKind === 'ova'
          ? 'OVA'
          : 'TV'
      : '';
  const mediaTypeLabel = activeItem.media_type.toUpperCase();
  const okSearchCount = searchStats.filter(s => s.ok).length;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      className="ef-anim-page fixed inset-0 z-[150] w-screen h-[100dvh] bg-[var(--bg)] flex flex-col overflow-hidden"
    >
      {/* Tactical Single-Line Dark Topbar (aligned with BookDetailPage / WorkDetailPage) */}
      <div
        className="shrink-0 flex items-center justify-between gap-2 px-2.5 py-2 sm:px-4 sm:py-2.5 bg-[var(--panel-head-bg)] text-[var(--panel-head-fg)] border-b border-[var(--panel-head-border)] border-t-[3px] border-t-[#f3c704] flex-nowrap"
        style={{ paddingTop: 'calc(8px + env(safe-area-inset-top))' }}
      >
        <div className="flex items-center gap-1.5 sm:gap-2 min-w-0 flex-1 overflow-hidden flex-nowrap">
          <Button
            variant="topbar"
            onClick={onClose}
            className="!px-2.5 sm:!px-3 !py-1 !text-[11.5px] sm:!text-[12px]"
          >
            ← 返回<span className="hidden sm:inline">频道</span>
          </Button>
          <span className="ef-mono text-[11px] sm:text-[12px] font-extrabold px-1.5 sm:px-2 py-0.5 bg-[#f3c704] text-[#181a1f] whitespace-nowrap shrink-0">
            {mediaTypeLabel}
          </span>
          <span className="ef-mono text-[11px] sm:text-[12px] font-bold text-[var(--panel-head-fg)] opacity-90 truncate min-w-0">
            {activeItem.title}
          </span>
        </div>

        <div className="flex items-center gap-1.5 shrink-0 flex-nowrap">
          {activeItem.in_library ? (
            <span className="ef-mono text-[10px] sm:text-[11px] font-extrabold px-1.5 sm:px-2 py-0.5 bg-[#00ffa2] text-[#181a1f] whitespace-nowrap shrink-0">
              IN LIBRARY
            </span>
          ) : activeItem.rating > 0 ? (
            <span className="ef-mono text-[10px] sm:text-[11px] font-extrabold px-1.5 sm:px-2 py-0.5 border border-[rgba(243,199,4,0.55)] text-[#f3c704] whitespace-nowrap shrink-0">
              SCORE {activeItem.rating.toFixed(1)}
            </span>
          ) : null}
        </div>
      </div>

      {/* Fixed Hero Metadata Header with Mobile Scroll-Collapse */}
      <div className={`cc-detail-fixed-head ${compact ? 'compact' : ''}`}>
        <div
          className="cc-detail-hero"
          onClick={e => {
            if (
              compactRef.current &&
              window.innerWidth <= 900 &&
              !(e.target as HTMLElement).closest('button, a')
            ) {
              setCompactState(false);
              compactLockRef.current = Date.now() + 360;
            }
          }}
        >
          <div className="cc-detail-cover-wrap">
            {activeItem.poster_url && !posterErr ? (
              <img
                src={posterProxyUrl(activeItem.poster_url, true)}
                alt={activeItem.title}
                onError={() => setPosterErr(true)}
                className="w-full h-full object-cover block"
              />
            ) : (
              <div className="w-full h-full grid place-items-center ef-mono text-[11px] font-bold text-[var(--text-3)]">
                NO POSTER
              </div>
            )}
          </div>

          <div className="flex-1 min-w-0 flex flex-col gap-2">
            <h1 className="cc-detail-title m-0 text-[15px] md:text-[20px] font-extrabold leading-[1.3] text-[var(--text)] break-words line-clamp-2 md:line-clamp-none">
              {activeItem.title}
            </h1>
            {activeItem.original_title && activeItem.original_title !== activeItem.title && (
              <div className="cc-detail-orig text-[12px] text-[var(--text-2)] -mt-1 break-words">
                {activeItem.original_title}
              </div>
            )}

            <div className="flex items-center gap-1.5 flex-wrap">
              {autoKindTag && (
                <span className="ef-mono text-[11px] font-bold px-2 py-0.5 bg-[var(--surface-3)] text-[var(--accent-tag-fg)] border border-[var(--border)]">
                  {autoKindTag}
                </span>
              )}
              {activeItem.year && (
                <span className="ef-mono text-[11px] font-bold px-2 py-0.5 bg-[var(--surface-3)] text-[var(--text)] border border-[var(--border)]">
                  {activeItem.year}
                </span>
              )}
              {activeItem.rating > 0 && (
                <span className="ef-mono text-[11px] font-extrabold px-2 py-0.5 bg-[var(--accent-ui)] text-[var(--accent-ui-ink)]">
                  SCORE {activeItem.rating.toFixed(1)}
                </span>
              )}
              {activeItem.status && (
                <span className="ef-mono text-[11px] font-bold px-2 py-0.5 bg-[var(--surface)] text-[var(--ok)] border border-[var(--border)]">
                  {activeItem.status}
                </span>
              )}
            </div>

            <div className="cc-detail-extra">
              <div className="cc-detail-extra-inner">
                {loadingDetail ? (
                  <div className="ef-mono text-[11.5px] text-[var(--text-3)]">正在同步详细信息...</div>
                ) : (
                  <p className="m-0 text-[12.5px] text-[var(--text-2)] leading-relaxed whitespace-pre-wrap max-h-[96px] overflow-y-auto pr-1">
                    {activeItem.overview || '暂无简介信息。'}
                  </p>
                )}
              </div>
            </div>

            {/* Streamlined Action Row: Season Picker (if series) + Smart Search + Movie Subscribe */}
            <div className="cc-detail-ops-wrap">
              <div className="cc-detail-ops-inner">
                <div className="pt-2.5 border-t border-[var(--border)] flex flex-wrap items-end justify-between gap-2.5">
                  <div className="flex flex-wrap items-end gap-2.5">
                    {!isSingleFilm && (
                      <div className="flex flex-col gap-1 min-w-[160px]">
                        <span className="text-[11.5px] font-bold text-[var(--text-2)]">选择季号</span>
                        <Dropdown
                          size="sm"
                          options={seasonOptions}
                          value={String(season)}
                          onChange={v => {
                            const nextS = Number(v) || 1;
                            searchSeqRef.current += 1;
                            searchAbortRef.current?.abort();
                            searchAbortRef.current = null;
                            setSearching(false);
                            setSeason(nextS);
                            setTorrents([]);
                            setGroups([]);
                            setSearchNote('');
                            setSearchStats([]);
                            setSearchQueries([]);
                            setShowDiag(false);
                            setCustomQuery('');
                            setResFilter('');
                            setFeatFilter('');
                          }}
                        />
                      </div>
                    )}
                  </div>

                  <div className="flex items-center gap-2 flex-wrap ml-auto">
                    <div className="w-full sm:w-[300px] min-w-[220px]">
                      <SearchBar
                        value={customQuery}
                        onChange={setCustomQuery}
                        onClear={() => setCustomQuery('')}
                        onEnter={() => {
                          if (!loadingDetail && !searching) void runSmartSearch();
                        }}
                        placeholder="自定义关键词覆写（留空自动智能检索）"
                        clearLabel="清空自定义关键词"
                      />
                    </div>
                    {isSingleFilm && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={subbingMovie || isMovieSubscribed}
                        onClick={() => void handleSubscribeMovie()}
                      >
                        {isMovieSubscribed ? '已订阅出源' : subbingMovie ? '订阅中...' : '+ 订阅出源'}
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="accent"
                      disabled={searching || loadingDetail}
                      onClick={() => void runSmartSearch()}
                    >
                      {loadingDetail ? '读取元数据...' : searching ? '智能检索中...' : '▶ 检索资源'}
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Independent Scrollable Body */}
      <div
        ref={scrollRef}
        onScroll={handleBodyScroll}
        className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden overscroll-contain pb-[calc(48px+env(safe-area-inset-bottom))]"
      >
        <div className="max-w-[1280px] mx-auto w-full px-3 sm:px-6 py-4 flex flex-col gap-4">
        {targetPreview && (
          <div className="px-3 py-1.5 bg-[var(--surface-2)] border border-[var(--border)] flex items-center gap-2 min-w-0">
            <span className="text-[11px] font-bold text-[var(--text-3)] shrink-0">
              预计入库路径
            </span>
            <span className="ef-mono text-[11px] text-[var(--ok)] truncate" title={targetPreview}>
              {targetPreview}
            </span>
          </div>
        )}

        {(searchNote || searchStats.length > 0) && (
          <div className="flex items-center flex-wrap gap-x-3 gap-y-1.5 px-1 min-w-0">
            {searchNote && (
              <span className="ef-mono text-[11.5px] text-[var(--text-2)] min-w-0 break-words">
                {searchNote}
              </span>
            )}
            {searchStats.length > 0 && (
              <button
                type="button"
                aria-expanded={showDiag}
                onClick={() => setShowDiag(prev => !prev)}
                className="ef-pressable ef-mono text-[11px] font-bold px-2 py-0.5 bg-[var(--surface-2)] border border-[var(--border-strong)] text-[var(--text-2)] hover:text-[var(--text)] hover:border-[var(--text-2)] cursor-pointer transition-colors whitespace-nowrap shrink-0"
              >
                {showDiag ? '收起 ▴' : `索引诊断 (${okSearchCount}/${searchStats.length}) ▾`}
              </button>
            )}
          </div>
        )}

        {showDiag && searchStats.length > 0 && (
          <div className="border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 flex flex-col gap-2">
            <div className="ef-mono text-[11px] text-[var(--text-3)] break-words leading-relaxed">
              <span className="font-bold text-[var(--accent-tag-fg)]">QUERIES:</span>{' '}
              <span className="text-[var(--text-2)]">
                {searchQueries.length > 0 ? searchQueries.join('  |  ') : '—'}
              </span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5">
              {searchStats.map((stat, idx) => (
                <div
                  key={`${stat.indexer_id}-${stat.indexer_name}-${idx}`}
                  className="min-w-0 border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 flex flex-col gap-1"
                >
                  <div className="flex items-center flex-wrap gap-x-2 gap-y-1 min-w-0">
                    <span
                      className={`ef-mono text-[10px] font-extrabold px-1.5 py-0.5 border whitespace-nowrap shrink-0 ${
                        stat.ok
                          ? 'bg-[var(--ok-bg)] text-[var(--ok)] border-[var(--ok)]/40'
                          : 'bg-[var(--danger-bg)] text-[var(--danger)] border-[var(--danger)]/40'
                      }`}
                    >
                      {stat.ok ? 'OK' : 'ERR'}
                    </span>
                    <span
                      className="text-[11.5px] font-bold text-[var(--text)] truncate min-w-0 flex-1"
                      title={stat.indexer_name}
                    >
                      {stat.indexer_name}
                    </span>
                    <span className="ef-mono text-[10.5px] font-bold text-[var(--text-2)] whitespace-nowrap shrink-0">
                      {stat.count} 条
                    </span>
                    <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)] whitespace-nowrap shrink-0">
                      {stat.latency_ms} MS
                    </span>
                  </div>
                  {!stat.ok && (
                    <div
                      className="ef-mono text-[10.5px] text-[var(--danger)] truncate"
                      title={stat.error || '未知错误'}
                    >
                      {stat.error || '未知错误'}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Quick Resolution & Subtitle/Format Filter Chips */}
        {!searching && torrents.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 px-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setResFilter('');
                  setFeatFilter('');
                }}
                className={filterChipCls(!resFilter && !featFilter)}
              >
                全部
              </button>
              {(['2160P', '1080P'] as const).map(r => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setResFilter(prev => (prev === r ? '' : r))}
                  className={filterChipCls(resFilter === r)}
                >
                  {r}
                </button>
              ))}
              {(isSingleFilm
                ? ([
                    { id: 'zh' as const, label: '中字' },
                    { id: 'remux' as const, label: 'REMUX' },
                  ] as const)
                : ([
                    { id: 'chs' as const, label: '简中' },
                    { id: 'cht' as const, label: '繁中' },
                    { id: 'pack' as const, label: '仅合集' },
                  ] as const)
              ).map(f => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setFeatFilter(prev => (prev === f.id ? '' : f.id))}
                  className={filterChipCls(featFilter === f.id)}
                >
                  {f.label}
                </button>
              ))}
            </div>
            {(resFilter || featFilter) && (
              <span className="ef-mono text-[11px] font-bold text-[var(--text-3)]">
                筛选命中 {filteredTorrents.length} / {torrents.length}
              </span>
            )}
          </div>
        )}

        {/* Results Area */}
        <div className="border border-[var(--border)] bg-[var(--surface-2)]">
          {searching ? (
            <div className="p-8 text-center ef-mono text-[12px] text-[var(--text-3)]">
              正在根据中/原名与季号智能检索并按字幕组归类...
            </div>
          ) : torrents.length === 0 ? (
            <div className="p-8 text-center text-[12.5px] text-[var(--text-3)]">
              {isSingleFilm
                ? '点击「▶ 检索资源」查找可用影片种子；若影片刚上映暂无资源，可点击「+ 订阅出源」自动蹲守并推送通知。'
                : '选择季号后点击「▶ 检索资源」，结果将按字幕组自动分组，可锁定字幕组订阅更新或点按单集直接下载。'}
            </div>
          ) : isSingleFilm ? (
            filteredTorrents.length === 0 ? (
              <div className="p-8 text-center text-[12.5px] text-[var(--text-3)]">
                当前快捷筛选条件下暂无匹配种子，可切换或点「全部」查看。
              </div>
            ) : (
            <div className="divide-y divide-[var(--border)]">
              {filteredTorrents.map((tor, i) => {
                const key = torrentKey(tor);
                const busy = pushingKeys.has(key);
                const done = pushedKeys.has(key);
                const sz = fmtSize(tor.size_bytes);
                return (
                  <div
                    key={`${key}-${i}`}
                    className="p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 hover:bg-[var(--surface)] transition-colors"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] font-bold text-[var(--text)] break-words leading-snug">
                        {tor.title}
                      </div>
                      <div className="mt-1.5 flex items-center gap-1.5 flex-wrap ef-mono text-[10.5px]">
                        <span className="px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text)] border border-[var(--border)]">
                          {tor.indexer_name || 'INDEXER'}
                        </span>
                        {tor.resolution && (
                          <span className="px-1.5 py-0.5 font-extrabold bg-[var(--accent-ui)] text-[var(--accent-ui-ink)]">
                            {tor.resolution}
                          </span>
                        )}
                        {tor.codec && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                            {tor.codec}
                          </span>
                        )}
                        {/\bREMUX\b/i.test(tor.title || '') && (
                          <span className="px-1.5 py-0.5 font-bold bg-[var(--ok-bg)] text-[var(--ok)] border border-[var(--ok)]/40">
                            REMUX
                          </span>
                        )}
                        {/(?<![A-Za-z0-9])(DV|DoVi|HDR10\+?|HDR)(?![A-Za-z0-9])/i.test(tor.title || '') && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                            HDR
                          </span>
                        )}
                        {/(中字|中英|双语|雙語|简中|繁中|简体|繁体|CHS|CHT|国语|粤语)/i.test(tor.title || '') && (
                          <span className="px-1.5 py-0.5 font-bold bg-[var(--surface-3)] text-[var(--accent-tag-fg)] border border-[var(--border)]">
                            中字
                          </span>
                        )}
                        {tor.subgroup && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-3)] border border-[var(--border)]">
                            {tor.subgroup}
                          </span>
                        )}
                        {tor.live_verified && (
                          <span className="px-1.5 py-0.5 font-extrabold bg-[var(--ok-bg)] text-[var(--ok)] border border-[var(--ok)]/40">
                            LIVE 实测 {tor.seeders} 种
                          </span>
                        )}
                        {sz && <span className="text-[var(--text-2)]">{sz}</span>}
                        <span className={tor.seeders > 0 ? 'text-[var(--ok)] font-bold' : 'text-[var(--text-3)]'}>
                          {tor.seeders > 0 ? `活跃做种 ${tor.seeders}` : `做种 ${tor.seeders}`}
                        </span>
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant={done ? 'outline' : 'accent'}
                      disabled={busy || done}
                      onClick={() => void handleDownload(tor)}
                      className="shrink-0"
                    >
                      {done ? '已推送' : busy ? '推送中...' : '▶ 下载并整理'}
                    </Button>
                  </div>
                );
              })}
            </div>
            )
          ) : filteredGroups.length === 0 ? (
            <div className="p-8 text-center text-[12.5px] text-[var(--text-3)]">
              当前快捷筛选条件下暂无匹配分组，可切换或点「全部」查看。
            </div>
          ) : (
            <div className="divide-y divide-[var(--border-strong)]">
              {filteredGroups.map(grp => {
                const grpKey = grp.subgroup.toLowerCase() || '__other__';
                const alreadySub = subscribedSubgroups.has(grpKey);
                const isSubbing = subbingGroups.has(grpKey);
                return (
                  <div key={grpKey} className="p-3 bg-[var(--surface)] flex flex-col gap-2.5">
                    <div className="flex items-center justify-between gap-2.5 flex-wrap pb-2 border-b border-[var(--border)]">
                      <div className="flex items-center gap-2 flex-wrap min-w-0">
                        <span className="px-2 py-0.5 text-[12px] font-extrabold bg-[var(--accent-ui)] text-[var(--accent-ui-ink)]">
                          {grp.label}
                        </span>
                        <span className="ef-mono text-[11px] font-bold text-[var(--text-2)]">
                          {grp.count} 条资源
                          {grp.episode_count > 0 ? ` · ${grp.episode_count} 集` : ''}
                          {grp.pack_count > 0 ? ` · ${grp.pack_count} 合集` : ''}
                        </span>
                        {grp.rss_url && (
                          <span className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-[var(--ok-bg)] text-[var(--ok)] border border-[var(--ok)]/40">
                            MIKAN RSS
                          </span>
                        )}
                        {typeof grp.episode_offset === 'number' && grp.episode_offset !== 0 && (
                          <span
                            title="已自动换算绝对集号为本季集号，下载与订阅将自动应用此偏移量"
                            className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-[var(--surface-2)] text-[var(--text-2)] border border-[var(--border-strong)]"
                          >
                            偏移 {grp.episode_offset}
                          </span>
                        )}
                        {grp.resolutions.slice(0, 2).map(r => (
                          <span
                            key={r}
                            className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text)] border border-[var(--border)]"
                          >
                            {r}
                          </span>
                        ))}
                      </div>

                      <Button
                        size="sm"
                        variant={alreadySub ? 'outline' : 'accent'}
                        disabled={isSubbing || alreadySub}
                        onClick={() => void handleSubscribeSubgroup(grp)}
                      >
                        {alreadySub
                          ? '已订阅此字幕组'
                          : isSubbing
                            ? '订阅中...'
                            : '+ 订阅追更'}
                      </Button>
                    </div>

                    {/* Uniform Episode Click-to-Download Chips (Zero 0KB noise) */}
                    <div className="flex flex-wrap gap-1.5">
                      {grp.items.map((tor, idx) => {
                        const key = torrentKey(tor);
                        const busy = pushingKeys.has(key);
                        const done = pushedKeys.has(key);
                        const epLabel = tor.is_pack
                          ? (tor.pack_label || '合集')
                          : tor.is_ova
                            ? `OVA${tor.episode ? ` ${String(tor.episode).padStart(2, '0')}` : ''}`
                            : tor.episode && tor.episode > 0
                              ? `E${String(tor.episode).padStart(2, '0')}`
                              : '资源';
                        const sz = fmtSize(tor.size_bytes);
                        const metaParts = [tor.resolution, sz].filter(Boolean).join(' · ');
                        return (
                          <button
                            key={`${key}-${idx}`}
                            type="button"
                            disabled={busy || done}
                            title={`${tor.title}\n来源: ${tor.indexer_name}${sz ? ` | 体积: ${sz}` : ''}${tor.seeders > 0 ? ` | 做种: ${tor.seeders}` : ''}\n点击直接下载并整理入库`}
                            onClick={() => void handleDownload(tor)}
                            className={`ef-pressable px-2.5 py-1.5 border text-left cursor-pointer inline-flex items-center gap-1.5 transition-colors ${
                              done
                                ? 'bg-[var(--ok-bg)] border-[var(--ok)] text-[var(--ok)] opacity-80 cursor-default'
                                : tor.is_pack
                                  ? 'bg-[var(--ok-bg)] border-[var(--ok)] text-[var(--ok)] hover:bg-[var(--ok)] hover:text-[#181a1f]'
                                  : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text)] hover:border-[var(--accent-ui)] hover:bg-[var(--accent-ui)] hover:text-[var(--accent-ui-ink)]'
                            } ${busy ? 'opacity-50' : ''}`}
                          >
                            <span className="ef-mono text-[12px] font-extrabold">
                              {done ? `${epLabel} 已推送` : busy ? '...' : epLabel}
                            </span>
                            {metaParts && (
                              <span className="ef-mono text-[10px] opacity-78">{metaParts}</span>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
      </div>
    </div>,
    document.body,
  );
}
