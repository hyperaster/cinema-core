import { useCallback, useEffect, useMemo, useState } from 'react';
import { cinemaApi, posterProxyUrl } from '../../api/client';
import type {
  AnimeKind,
  MediaItem,
  SubgroupTorrentGroup,
  SubscriptionItem,
  TorrentResult,
} from '../../api/types';
import { Button, Dropdown, Modal, OptionGroup, useToast } from '../endfield';

interface MediaDetailModalProps {
  open: boolean;
  item: MediaItem | null;
  existingSubs?: SubscriptionItem[];
  onClose: () => void;
  onTaskCreated: () => void;
  onSubscribed?: () => void;
}

function fmtSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '-';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024).toFixed(0)} KB`;
}

export function MediaDetailModal({
  open,
  item,
  existingSubs = [],
  onClose,
  onTaskCreated,
  onSubscribed,
}: MediaDetailModalProps) {
  const { toast } = useToast();
  const [detail, setDetail] = useState<MediaItem | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [animeKind, setAnimeKind] = useState<AnimeKind>('tv');
  const [season, setSeason] = useState(1);

  const [searching, setSearching] = useState(false);
  const [torrents, setTorrents] = useState<TorrentResult[]>([]);
  const [groups, setGroups] = useState<SubgroupTorrentGroup[]>([]);
  const [searchNote, setSearchNote] = useState('');
  const [pushingKey, setPushingKey] = useState('');
  const [subbingGroup, setSubbingGroup] = useState('');
  const [localSubbedGroups, setLocalSubbedGroups] = useState<Set<string>>(new Set());

  const itemId = item ? (item.source === 'bangumi' ? item.bgm_id : item.tmdb_id) : '';
  const itemMediaType = item?.media_type ?? 'movie';
  const itemSource = item?.source ?? 'tmdb';

  useEffect(() => {
    if (!open || !item) return;
    setDetail(item);
    setTorrents([]);
    setGroups([]);
    setSearchNote('');
    setAnimeKind((item.anime_kind as AnimeKind) || 'tv');
    setSeason(item.seasons?.[0]?.season_number || 1);
    setLocalSubbedGroups(new Set());

    if (!itemId) return;
    let cancelled = false;
    setLoadingDetail(true);
    cinemaApi
      .mediaDetail(itemMediaType, itemId, itemSource)
      .then(res => {
        if (cancelled) return;
        setDetail(res.item);
        if (res.item.anime_kind) setAnimeKind(res.item.anime_kind as AnimeKind);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, itemId, itemMediaType, itemSource]);

  const activeItem = detail || item;

  // Track which subgroups are already subscribed for this work + season
  const subscribedSubgroups = useMemo(() => {
    const out = new Set<string>(localSubbedGroups);
    if (!activeItem) return out;
    for (const s of existingSubs) {
      const sameWork =
        (activeItem.tmdb_id && s.tmdb_id === activeItem.tmdb_id) ||
        (activeItem.bgm_id && s.bgm_id === activeItem.bgm_id) ||
        s.title.toLowerCase() === activeItem.title.toLowerCase();
      if (sameWork && (s.season || 1) === season && s.subgroup) {
        out.add(s.subgroup.toLowerCase());
      }
    }
    return out;
  }, [activeItem, existingSubs, season, localSubbedGroups]);

  const runSmartSearch = useCallback(async () => {
    if (!activeItem) return;
    setSearching(true);
    setSearchNote('');
    try {
      const res = await cinemaApi.smartSearchMedia({
        media_type: activeItem.media_type,
        title: activeItem.title,
        original_title: activeItem.original_title || activeItem.title,
        year: activeItem.year,
        season,
        anime_kind: activeItem.media_type === 'anime' ? animeKind : '',
      });
      setTorrents(res.results);
      setGroups(res.groups);
      if (res.message) {
        setSearchNote(res.message);
      } else {
        const okCnt = res.stats.filter(s => s.ok).length;
        setSearchNote(
          `已自动检索 ${res.stats.length} 个索引器（${okCnt} 成功），命中 ${res.results.length} 条资源，聚合 ${res.groups.length} 个分组`,
        );
      }
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSearching(false);
    }
  }, [activeItem, season, animeKind, toast]);

  const handleDownload = async (tor: TorrentResult) => {
    if (!activeItem) return;
    const key = tor.info_hash || tor.download_url || tor.magnet_url || tor.title;
    setPushingKey(key);
    try {
      await cinemaApi.createTask({
        media_type: activeItem.media_type,
        anime_kind: activeItem.media_type === 'anime' ? animeKind : '',
        tmdb_id: activeItem.tmdb_id,
        bgm_id: activeItem.bgm_id,
        title: activeItem.title,
        original_title: activeItem.original_title || activeItem.title,
        year: activeItem.year,
        poster_url: activeItem.poster_url,
        season: tor.season || season,
        episode: tor.episode || 0,
        episode_offset: 0,
        is_season_pack: Boolean(tor.is_pack),
        indexer_id: tor.indexer_id,
        indexer_name: tor.indexer_name,
        torrent_name: tor.title,
        download_url: tor.download_url,
        magnet_url: tor.magnet_url,
        info_hash: tor.info_hash,
        size_bytes: tor.size_bytes,
      });
      toast(
        tor.episode && !tor.is_pack
          ? `已推送第 ${tor.episode} 集下载并绑定自动整理`
          : '已推送至下载器并绑定自动整理入库',
      );
      onTaskCreated();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setPushingKey('');
    }
  };

  const handleSubscribeSubgroup = async (grp: SubgroupTorrentGroup) => {
    if (!activeItem || activeItem.media_type === 'movie') return;
    const sg = grp.subgroup.trim();
    const key = sg.toLowerCase() || '__other__';
    setSubbingGroup(key);
    try {
      const seasonInfo = activeItem.seasons?.find(s => s.season_number === season);
      const totalEps = seasonInfo?.episode_count || activeItem.eps || activeItem.number_of_episodes || 0;
      const indexerIds = Array.from(
        new Set(grp.items.map(x => x.indexer_id).filter(id => id > 0)),
      );
      await cinemaApi.createSubscription({
        media_type: activeItem.media_type,
        anime_kind: activeItem.media_type === 'anime' ? animeKind : '',
        tmdb_id: activeItem.tmdb_id,
        bgm_id: activeItem.bgm_id,
        title: activeItem.title,
        original_title: activeItem.original_title || activeItem.title,
        year: activeItem.year,
        poster_url: activeItem.poster_url,
        season,
        total_episodes: totalEps,
        current_episode: 0,
        episode_offset: 0,
        status: 'ongoing',
        enabled: true,
        subgroup: sg,
        indexer_ids: indexerIds,
      });
      if (sg) {
        setLocalSubbedGroups(prev => {
          const next = new Set(prev);
          next.add(sg.toLowerCase());
          return next;
        });
      }
      toast(
        sg
          ? `已锁定字幕组「${sg}」开启第 ${season} 季追更订阅`
          : `已开启第 ${season} 季追更订阅`,
      );
      onSubscribed?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSubbingGroup('');
    }
  };

  if (!activeItem) return null;

  const isSingleFilm =
    activeItem.media_type === 'movie' || (activeItem.media_type === 'anime' && animeKind === 'movie');

  const seasonOptions =
    activeItem.seasons && activeItem.seasons.length > 0
      ? activeItem.seasons.map(s => ({
          value: String(s.season_number),
          label: `${s.name}${s.episode_count > 0 ? ` (${s.episode_count} 集)` : ''}`,
        }))
      : [{ value: '1', label: '第 1 季' }];

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`${activeItem.media_type.toUpperCase()} // ${activeItem.title}`}
      kicker="MEDIA DETAIL & SUBGROUP DISPATCH"
      size="lg"
      dismissOnBackdrop={false}
    >
      <div className="flex flex-col gap-4">
        {/* Top Meta Strip */}
        <div className="flex flex-col sm:flex-row gap-4 p-3.5 bg-[var(--surface-2)] border border-[var(--border)]">
          <div className="w-[116px] shrink-0 aspect-[2/3] bg-[var(--surface-3)] border border-[var(--border-strong)] overflow-hidden self-start">
            {activeItem.poster_url ? (
              <img
                src={posterProxyUrl(activeItem.poster_url, true)}
                alt={activeItem.title}
                className="w-full h-full object-cover"
              />
            ) : (
              <div className="w-full h-full grid place-items-center ef-mono text-[11px] text-[var(--text-3)]">
                NO POSTER
              </div>
            )}
          </div>

          <div className="flex-1 min-w-0 flex flex-col gap-2.5">
            <div className="flex items-start justify-between gap-2 flex-wrap">
              <div className="min-w-0">
                <h3 className="m-0 text-[16px] font-extrabold text-[var(--text)] break-words">
                  {activeItem.title}
                </h3>
                {activeItem.original_title && activeItem.original_title !== activeItem.title && (
                  <div className="text-[12px] text-[var(--text-2)] mt-0.5 break-words">
                    {activeItem.original_title}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-1.5 flex-wrap">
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
            </div>

            {loadingDetail ? (
              <div className="ef-mono text-[11.5px] text-[var(--text-3)]">正在同步详细信息...</div>
            ) : (
              <p className="m-0 text-[12.5px] text-[var(--text-2)] leading-relaxed line-clamp-3">
                {activeItem.overview || '暂无简介信息。'}
              </p>
            )}

            {/* Streamlined Action Row: Kind (Anime) + Season Picker + Smart Search Button on the right */}
            <div className="pt-2.5 mt-auto border-t border-[var(--border)] flex flex-wrap items-end justify-between gap-2.5">
              <div className="flex flex-wrap items-end gap-2.5">
                {activeItem.media_type === 'anime' && (
                  <div className="flex flex-col gap-1">
                    <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)]">ANIME KIND // 整理形态</span>
                    <OptionGroup
                      options={[
                        { value: 'tv', label: 'TV' },
                        { value: 'movie', label: '剧场版' },
                        { value: 'ova', label: 'OVA' },
                      ]}
                      value={animeKind}
                      onChange={v => setAnimeKind(v as AnimeKind)}
                    />
                  </div>
                )}

                {!isSingleFilm && (
                  <div className="flex flex-col gap-1 min-w-[150px]">
                    <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)]">SEASON // 选择季号</span>
                    <Dropdown
                      size="sm"
                      options={seasonOptions}
                      value={String(season)}
                      onChange={v => setSeason(Number(v) || 1)}
                    />
                  </div>
                )}
              </div>

              <Button variant="accent" disabled={searching} onClick={() => void runSmartSearch()}>
                {searching ? '智能检索中...' : '▶ 检索资源'}
              </Button>
            </div>
          </div>
        </div>

        {searchNote && (
          <div className="ef-mono text-[11.5px] text-[var(--text-2)] px-1">{searchNote}</div>
        )}

        {/* Results Area */}
        <div className="border border-[var(--border)] bg-[var(--surface-2)] max-h-[400px] overflow-y-auto">
          {searching ? (
            <div className="p-8 text-center ef-mono text-[12px] text-[var(--text-3)]">
              正在根据中/原名与季号智能并发检索并按字幕组归类...
            </div>
          ) : torrents.length === 0 ? (
            <div className="p-8 text-center text-[12.5px] text-[var(--text-3)]">
              {isSingleFilm
                ? '点击「▶ 检索资源」自动检索该影片的可用种子并一键下载入库。'
                : '选择季号后点击「▶ 检索资源」，结果将按字幕组自动分组，可按组开启追更或点按单集直接下载。'}
            </div>
          ) : isSingleFilm ? (
            /* Movie & Anime Film flat ranked list */
            <div className="divide-y divide-[var(--border)]">
              {torrents.map((tor, i) => {
                const key = tor.info_hash || tor.download_url || tor.magnet_url || `${tor.title}-${i}`;
                const busy = pushingKey === key;
                return (
                  <div
                    key={key}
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
                          <span className="px-1.5 py-0.5 bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] font-extrabold">
                            {tor.resolution}
                          </span>
                        )}
                        {tor.codec && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                            {tor.codec}
                          </span>
                        )}
                        {tor.subgroup && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                            {tor.subgroup}
                          </span>
                        )}
                        <span className="text-[var(--text-2)]">SIZE {fmtSize(tor.size_bytes)}</span>
                        <span className="text-[var(--ok)]">SEEDS {tor.seeders}</span>
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="accent"
                      disabled={busy}
                      onClick={() => void handleDownload(tor)}
                      className="shrink-0"
                    >
                      {busy ? '推送中...' : '▶ 下载并整理'}
                    </Button>
                  </div>
                );
              })}
            </div>
          ) : (
            /* TV & Anime: Grouped by Subgroup, with Subscribe Button on Group Right + Clickable Individual Episodes */
            <div className="divide-y divide-[var(--border-strong)]">
              {groups.map(grp => {
                const grpKey = grp.subgroup.toLowerCase() || '__other__';
                const alreadySub = Boolean(grp.subgroup && subscribedSubgroups.has(grp.subgroup.toLowerCase()));
                const isSubbing = subbingGroup === grpKey;
                return (
                  <div key={grpKey} className="p-3 bg-[var(--surface)] flex flex-col gap-2.5">
                    {/* Subgroup Header Bar */}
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
                        {grp.resolutions.slice(0, 2).map(r => (
                          <span
                            key={r}
                            className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text)] border border-[var(--border)]"
                          >
                            {r}
                          </span>
                        ))}
                      </div>

                      {activeItem.media_type !== 'movie' && (
                        <Button
                          size="sm"
                          variant={alreadySub ? 'outline' : 'accent'}
                          disabled={isSubbing || alreadySub}
                          onClick={() => void handleSubscribeSubgroup(grp)}
                        >
                          {alreadySub
                            ? '✓ 已追更此字幕组'
                            : isSubbing
                              ? '订阅中...'
                              : grp.is_named
                                ? '+ 订阅追更'
                                : '+ 订阅全源'}
                        </Button>
                      )}
                    </div>

                    {/* Individual Episode Click-to-Download Grid */}
                    <div className="flex flex-wrap gap-1.5">
                      {grp.items.map((tor, idx) => {
                        const key = tor.info_hash || tor.download_url || tor.magnet_url || `${tor.title}-${idx}`;
                        const busy = pushingKey === key;
                        const epLabel = tor.is_pack
                          ? '合集'
                          : tor.is_ova
                            ? `OVA${tor.episode ? ` ${String(tor.episode).padStart(2, '0')}` : ''}`
                            : tor.episode && tor.episode > 0
                              ? `E${String(tor.episode).padStart(2, '0')}`
                              : `#${idx + 1}`;
                        return (
                          <button
                            key={key}
                            type="button"
                            disabled={busy}
                            title={`${tor.title}\n来源: ${tor.indexer_name} | 体积: ${fmtSize(tor.size_bytes)} | 做种: ${tor.seeders}\n点击直接下载并整理入库`}
                            onClick={() => void handleDownload(tor)}
                            className={`ef-pressable px-2.5 py-1.5 border text-left cursor-pointer flex items-center gap-1.5 transition-colors ${
                              tor.is_pack
                                ? 'bg-[var(--ok-bg)] border-[var(--ok)] text-[var(--ok)] hover:bg-[var(--ok)] hover:text-[#181a1f]'
                                : 'bg-[var(--surface-2)] border-[var(--border-strong)] text-[var(--text)] hover:border-[var(--accent-ui)] hover:bg-[var(--accent-ui)] hover:text-[var(--accent-ui-ink)]'
                            } ${busy ? 'opacity-50' : ''}`}
                          >
                            <span className="ef-mono text-[12px] font-extrabold">
                              {busy ? '...' : epLabel}
                            </span>
                            {tor.resolution && (
                              <span className="ef-mono text-[10px] opacity-80">{tor.resolution}</span>
                            )}
                            {tor.size_bytes > 0 && (
                              <span className="ef-mono text-[10px] opacity-70">{fmtSize(tor.size_bytes)}</span>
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
    </Modal>
  );
}
