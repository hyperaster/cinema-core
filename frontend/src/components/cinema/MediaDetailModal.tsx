import { useCallback, useEffect, useState } from 'react';
import { cinemaApi, posterProxyUrl } from '../../api/client';
import type { AnimeKind, MediaItem, TorrentResult } from '../../api/types';
import { Button, Dropdown, Field, Modal, OptionGroup, useToast } from '../endfield';

interface MediaDetailModalProps {
  open: boolean;
  item: MediaItem | null;
  initialPackMode?: boolean;
  onClose: () => void;
  onTaskCreated: () => void;
  onSubscribe?: (item: MediaItem) => void;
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
  initialPackMode = false,
  onClose,
  onTaskCreated,
  onSubscribe,
}: MediaDetailModalProps) {
  const { toast } = useToast();
  const [detail, setDetail] = useState<MediaItem | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [searchQuery, setSearchQuery] = useState('');
  const [animeKind, setAnimeKind] = useState<AnimeKind>('tv');
  const [season, setSeason] = useState(1);
  const [episode, setEpisode] = useState(0);
  const [episodeOffset, setEpisodeOffset] = useState(0);
  const [isPack, setIsPack] = useState(false);

  const [searching, setSearching] = useState(false);
  const [torrents, setTorrents] = useState<TorrentResult[]>([]);
  const [searchNote, setSearchNote] = useState('');
  const [pushingKey, setPushingKey] = useState('');

  const itemId = item ? (item.source === 'bangumi' ? item.bgm_id : item.tmdb_id) : '';
  const itemMediaType = item?.media_type ?? 'movie';
  const itemSource = item?.source ?? 'tmdb';

  useEffect(() => {
    if (!open || !item) return;
    setDetail(item);
    setTorrents([]);
    setSearchNote('');
    setSearchQuery(item.title || item.original_title || '');
    setAnimeKind((item.anime_kind as AnimeKind) || 'tv');
    setSeason(1);
    setEpisode(0);
    setEpisodeOffset(0);
    setIsPack(initialPackMode);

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
  }, [open, itemId, itemMediaType, itemSource, initialPackMode]);

  const activeItem = detail || item;

  const runSearch = useCallback(
    async (overrideQ?: string, packMode?: boolean) => {
      if (!activeItem) return;
      const q = (overrideQ ?? searchQuery).trim();
      if (!q) {
        toast('请输入检索关键词');
        return;
      }
      setSearching(true);
      setSearchNote('');
      try {
        const res = await cinemaApi.searchIndexers({
          query: q,
          media_type: activeItem.media_type,
          prefer_pack: packMode ?? isPack,
        });
        setTorrents(res.results);
        if (res.message) {
          setSearchNote(res.message);
        } else {
          const okCnt = res.stats.filter(s => s.ok).length;
          setSearchNote(`已搜索 ${res.stats.length} 个索引器（${okCnt} 个成功），命中 ${res.results.length} 条资源`);
        }
      } catch (e) {
        toast(e instanceof Error ? e.message : String(e));
      } finally {
        setSearching(false);
      }
    },
    [activeItem, searchQuery, isPack, toast],
  );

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
        season,
        episode,
        episode_offset: episodeOffset,
        is_season_pack: isPack || tor.is_pack,
        indexer_id: tor.indexer_id,
        indexer_name: tor.indexer_name,
        torrent_name: tor.title,
        download_url: tor.download_url,
        magnet_url: tor.magnet_url,
        info_hash: tor.info_hash,
        size_bytes: tor.size_bytes,
      });
      toast('已推送至 QBITTORRENT 并绑定自动整理任务');
      onTaskCreated();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setPushingKey('');
    }
  };

  if (!activeItem) return null;

  const seasonOptions =
    activeItem.seasons && activeItem.seasons.length > 0
      ? activeItem.seasons.map(s => ({
          value: String(s.season_number),
          label: `${s.name} (${s.episode_count} 集)`,
        }))
      : [{ value: '1', label: '第 1 季' }];

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`${activeItem.media_type.toUpperCase()} // ${activeItem.title}`}
      kicker="MEDIA DETAIL & TORRENT DISPATCH"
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

          <div className="flex-1 min-w-0 flex flex-col gap-2">
            <div className="flex items-start justify-between gap-2 flex-wrap">
              <div className="min-w-0">
                <h3 className="m-0 text-[16px] font-extrabold text-[var(--text)] break-words">
                  {activeItem.title}
                </h3>
                {activeItem.original_title && (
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
              <p className="m-0 text-[12.5px] text-[var(--text-2)] leading-relaxed line-clamp-4">
                {activeItem.overview || '暂无简介信息。'}
              </p>
            )}

            {/* Metadata Binding Controls (Ani-RSS Mode) */}
            <div className="pt-2 border-t border-[var(--border)] grid grid-cols-1 md:grid-cols-3 gap-2.5">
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

              {activeItem.media_type !== 'movie' && !(activeItem.media_type === 'anime' && animeKind === 'movie') && (
                <>
                  <div className="flex flex-col gap-1">
                    <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)]">SEASON // 绑定季号</span>
                    <Dropdown
                      size="sm"
                      options={seasonOptions}
                      value={String(season)}
                      onChange={v => setSeason(Number(v) || 1)}
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <Field
                      label="指定集号"
                      type="number"
                      min={0}
                      value={episode}
                      onChange={e => setEpisode(Math.max(0, Number(e.target.value) || 0))}
                    />
                    <Field
                      label="集数偏移"
                      type="number"
                      value={episodeOffset}
                      onChange={e => setEpisodeOffset(Number(e.target.value) || 0)}
                    />
                  </div>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Torrent Search Bar */}
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex-1 min-w-[220px] relative">
              <Field
                label="SEARCH // 按频道索引器检索种子"
                value={searchQuery}
                onChange={e => setSearchQuery(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter') void runSearch();
                }}
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  className="absolute right-2.5 bottom-[9px] text-[12px] text-[var(--text-3)] hover:text-[var(--text)] cursor-pointer bg-transparent border-0 px-1"
                  aria-label="清空"
                >
                  ✕
                </button>
              )}
            </div>
            {activeItem.original_title && activeItem.original_title !== activeItem.title && (
              <Button
                variant="outline"
                onClick={() => {
                  setSearchQuery(activeItem.original_title);
                  void runSearch(activeItem.original_title);
                }}
              >
                用原名搜
              </Button>
            )}
            {activeItem.media_type !== 'movie' && (
              <Button
                variant={isPack ? 'accent' : 'outline'}
                onClick={() => {
                  const next = !isPack;
                  setIsPack(next);
                  void runSearch(undefined, next);
                }}
              >
                {isPack ? '整季优先: 开' : '整季优先'}
              </Button>
            )}
            <Button variant="accent" disabled={searching} onClick={() => void runSearch()}>
              {searching ? '检索中...' : '▶ 检索资源'}
            </Button>
            {activeItem.media_type !== 'movie' && onSubscribe && (
              <Button
                variant="outline"
                onClick={() => {
                  onSubscribe(activeItem);
                }}
              >
                + 订阅追更
              </Button>
            )}
          </div>
          {searchNote && (
            <div className="ef-mono text-[11.5px] text-[var(--text-2)]">{searchNote}</div>
          )}
        </div>

        {/* Results Table */}
        <div className="border border-[var(--border)] bg-[var(--surface-2)] max-h-[340px] overflow-y-auto">
          {searching ? (
            <div className="p-6 text-center ef-mono text-[12px] text-[var(--text-3)]">
              正在并发查询对应频道的已启用索引器...
            </div>
          ) : torrents.length === 0 ? (
            <div className="p-6 text-center text-[12.5px] text-[var(--text-3)]">
              点击上方「检索资源」从已启用的对应分类索引器获取种子，选中后将自动推送下载并按模板整理入库。
            </div>
          ) : (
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
                        {tor.is_pack && (
                          <span className="px-1.5 py-0.5 bg-[var(--ok)]/15 text-[var(--ok)] border border-[var(--ok)]/40 font-bold">
                            合集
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
          )}
        </div>
      </div>
    </Modal>
  );
}
