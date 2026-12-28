import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  CardDensity,
  InventoryItem,
  InventoryResponse,
  MediaType,
  PosterPageSize,
} from '../../api/types';
import { Button, Dropdown, Panel, SearchBar, useToast } from '../endfield';

interface InventoryPanelProps {
  mediaType: MediaType;
  cardDensity: CardDensity;
  pageSize: PosterPageSize;
  onGoSettings: () => void;
}

const SORT_OPTIONS = [
  { value: 'date_desc', label: '最近入库' },
  { value: 'year_desc', label: '年份倒序' },
  { value: 'rating_desc', label: '评分优先' },
  { value: 'title_asc', label: '标题排序' },
];

function formatDate(raw: string): string {
  const s = (raw || '').trim();
  if (!s) return '—';
  const m = s.match(/^\d{4}-\d{2}-\d{2}/);
  if (m) return m[0];
  const d = new Date(s);
  if (!Number.isNaN(d.getTime())) {
    const y = d.getFullYear();
    const mo = String(d.getMonth() + 1).padStart(2, '0');
    const da = String(d.getDate()).padStart(2, '0');
    return `${y}-${mo}-${da}`;
  }
  return s.slice(0, 10);
}

export function InventoryPanel({ mediaType, cardDensity, pageSize, onGoSettings }: InventoryPanelProps) {
  const { toast } = useToast();

  const [query, setQuery] = useState('');
  const [committedQuery, setCommittedQuery] = useState('');
  const [sort, setSort] = useState('date_desc');
  const [page, setPage] = useState(1);
  const [data, setData] = useState<InventoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [scanning, setScanning] = useState(false);
  const [posterErrors, setPosterErrors] = useState<Set<string>>(new Set());
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed === committedQuery) return;
    const t = window.setTimeout(() => {
      setCommittedQuery(trimmed);
      setPage(1);
    }, 350);
    return () => window.clearTimeout(t);
  }, [query, committedQuery]);

  useEffect(() => {
    setPage(1);
  }, [pageSize]);

  const load = useCallback(
    async (force = false) => {
      const seq = ++seqRef.current;
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setLoading(true);
      setErr('');
      try {
        const res = await cinemaApi.mediaInventory(
          mediaType,
          {
            q: committedQuery,
            sort,
            page: String(page),
            page_size: String(pageSize),
            force: force ? '1' : '',
          },
          ctrl.signal,
        );
        if (ctrl.signal.aborted || seq !== seqRef.current) return;
        setData(res);
        if (Number.isInteger(res.page) && res.page > 0 && res.page !== page) {
          setPage(res.page);
        }
      } catch (e) {
        if (ctrl.signal.aborted || seq !== seqRef.current || (e instanceof DOMException && e.name === 'AbortError')) {
          return;
        }
        setErr(e instanceof Error ? e.message : String(e));
      } finally {
        if (!ctrl.signal.aborted && seq === seqRef.current) {
          setLoading(false);
        }
      }
    },
    [mediaType, committedQuery, sort, page, pageSize],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const handleScan = async () => {
    setScanning(true);
    try {
      const res = await cinemaApi.refreshMediaServer();
      toast(res.message || (res.ok ? '已触发媒体库扫描刷新' : '触发媒体库扫描失败'));
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setScanning(false);
    }
  };

  const resetFilters = () => {
    setQuery('');
    setCommittedQuery('');
    setSort('date_desc');
    setPage(1);
  };

  const copyPath = async (text: string) => {
    if (!text) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      toast('文件路径已复制到剪贴板');
    } catch {
      toast('复制失败，请手动选择路径');
    }
  };

  const items = data?.items || [];
  const totalPages = Math.max(1, data?.total_pages || 1);
  const pageOptions = useMemo(
    () =>
      Array.from({ length: totalPages }, (_, i) => ({
        value: String(i + 1),
        label: `PAGE ${i + 1} / ${totalPages}`,
      })),
    [totalPages],
  );

  const dataError = data?.error || '';
  const hasError = Boolean(err || dataError);
  const isDisabled = Boolean(data && !data.enabled);
  const isUnconfigured = Boolean(data && data.enabled && !data.configured);
  const isUnbound = Boolean(data && data.enabled && data.configured && !data.library_id);
  const blocked = Boolean(hasError || isDisabled || isUnconfigured || isUnbound);

  const blockedMessage = (() => {
    if (err) return err;
    if (dataError) return dataError;
    if (isDisabled) return data?.message || '库存监控未开启，请在系统设置中开启。';
    if (isUnconfigured) return data?.message || '尚未配置 EMBY / JELLYFIN 地址或密钥。';
    if (isUnbound) return data?.message || '尚未在系统设置中为该频道绑定媒体库。';
    return '';
  })();

  const renderCard = (item: InventoryItem) => {
    const posterSrc = item.poster_url && item.has_poster && !posterErrors.has(item.id) ? item.poster_url : '';
    const isSeries = item.item_type === 'Series';
    const dateStr = formatDate(item.date_created);
    return (
      <article
        key={item.id || item.name}
        className="ef-chamfer-card bg-[var(--surface)] border border-[var(--border)] shadow-[var(--card-shadow)] flex flex-col overflow-hidden min-w-0 w-full"
      >
        <div className="relative w-full aspect-[2/3] bg-[var(--surface-3)] overflow-hidden border-b border-[var(--border)]">
          {posterSrc ? (
            <img
              src={posterSrc}
              alt={item.name}
              loading="lazy"
              onError={() =>
                setPosterErrors(prev => {
                  const next = new Set(prev);
                  next.add(item.id);
                  return next;
                })
              }
              className="w-full h-full object-cover block"
            />
          ) : (
            <div className="w-full h-full flex flex-col items-center justify-center gap-1.5 px-3 text-center bg-[var(--surface-2)]">
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                className="text-[var(--text-3)]"
              >
                <rect x="2" y="4" width="20" height="16" />
                <polygon points="10,9 15,12 10,15" fill="currentColor" stroke="none" />
              </svg>
              <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)] uppercase truncate max-w-full">
                {item.year || 'NO POSTER'}
              </span>
            </div>
          )}

          <div className="absolute top-[6px] left-[6px] flex items-center gap-1">
            {item.year && (
              <span className="ef-mono text-[10px] font-bold px-1.5 py-[1px] bg-[rgba(16,16,16,0.84)] text-[#f3f4f6]">
                {item.year}
              </span>
            )}
            {isSeries && (
              <span className="ef-mono text-[10px] font-extrabold px-1.5 py-[1px] bg-[rgba(24,26,31,0.86)] text-[#f3c704] border border-[rgba(243,199,4,0.45)]">
                SERIES
              </span>
            )}
          </div>

          {isSeries && item.episode_count > 0 && (
            <span className="ef-mono text-[10px] font-bold px-1.5 py-[1px] bg-[rgba(16,16,16,0.84)] text-[#e5e7eb] absolute bottom-[6px] left-[6px]">
              {item.episode_count} 集
            </span>
          )}

          {item.rating > 0 && (
            <span className="ef-mono text-[10.5px] font-extrabold px-1.5 py-[1px] bg-[#f3c704] text-[#181a1f] absolute bottom-[6px] right-[6px]">
              {item.rating.toFixed(1)}
            </span>
          )}
        </div>

        <div className="px-2.5 py-2 flex flex-col gap-1.5 min-w-0">
          <div
            title={item.name}
            className="text-[12.5px] font-bold text-[var(--text)] leading-[1.28] line-clamp-2 break-words"
          >
            {item.name || '—'}
          </div>
          <div
            title={item.original_title || item.name}
            className="text-[11px] text-[var(--text-3)] leading-[1.2] truncate"
          >
            {item.original_title && item.original_title !== item.name ? item.original_title : '—'}
          </div>
          <div className="flex items-center gap-1 flex-wrap ef-mono text-[10px] min-w-0">
            {item.tmdb_id && (
              <span className="px-1.5 py-[1px] bg-[var(--surface-2)] text-[var(--text)] border border-[var(--border-strong)] font-bold whitespace-nowrap">
                TMDB {item.tmdb_id}
              </span>
            )}
            {item.bgm_id && (
              <span className="px-1.5 py-[1px] bg-[var(--surface-3)] text-[var(--text-2)] border border-[var(--border)] font-bold whitespace-nowrap">
                BGM {item.bgm_id}
              </span>
            )}
            <span className="px-1.5 py-[1px] bg-[var(--surface)] text-[var(--text-3)] border border-[var(--border)] whitespace-nowrap">
              入库 {dateStr}
            </span>
          </div>
          {item.path ? (
            <button
              type="button"
              title="点击复制文件路径"
              onClick={() => void copyPath(item.path)}
              className="ef-pressable text-left w-full border-0 bg-transparent p-0 cursor-pointer ef-mono text-[10px] leading-[1.35] text-[var(--text-2)] hover:text-[var(--accent-tag-fg)] break-all line-clamp-2"
            >
              {item.path}
            </button>
          ) : (
            <span className="ef-mono text-[10px] text-[var(--text-3)]">—</span>
          )}
        </div>
      </article>
    );
  };

  return (
    <Panel
      className="cm-panel"
      idx="01"
      title="INVENTORY // 我的库存"
      headRight={
        <div className="flex items-center gap-1.5 flex-wrap">
          <Button size="sm" variant="topbar" disabled={scanning} onClick={() => void handleScan()}>
            {scanning ? '扫描中...' : '↻ 扫描媒体库'}
          </Button>
          <Button size="sm" variant="topbar" disabled={loading} onClick={() => void load(true)}>
            {loading ? '刷新中...' : '↻ 刷新库存'}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-3.5">
        {data && (
          <div className="flex items-center gap-2 flex-wrap ef-mono text-[11px]">
            <span className="px-2 py-1 border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text-2)] font-bold">
              LIBRARY // {data.library_name || data.library_id || 'UNBOUND'}
            </span>
            <span className="px-2 py-1 border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text)] font-bold">
              TOTAL // {data.total_all ?? data.total ?? 0} 部
            </span>
            {committedQuery && (
              <span className="px-2 py-1 border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] font-bold">
                MATCH // {data.total ?? 0} 部
              </span>
            )}
          </div>
        )}

        {!blocked && (
          <>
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
                placeholder="按片名、路径或 ID 搜索"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border)]">
              <div className="flex flex-wrap items-center gap-1.5">
                <Dropdown
                  size="sm"
                  options={SORT_OPTIONS}
                  value={sort}
                  onChange={v => {
                    setSort(v);
                    setPage(1);
                  }}
                />
              </div>
              <Button
                size="sm"
                variant="outline"
                className="ml-auto shrink-0 h-[32px] !px-2.5 text-[12px]"
                onClick={resetFilters}
              >
                重置筛选
              </Button>
            </div>
          </>
        )}

        {loading && !data ? (
          <div className="min-h-[360px] grid place-items-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">
            正在读取媒体库库存...
          </div>
        ) : blocked ? (
          <div className="min-h-[240px] py-10 px-4 text-center flex flex-col items-center justify-center gap-3 border border-[var(--border)] bg-[var(--surface-2)]">
            <div className={`${hasError ? 'ef-telemetry err' : 'ef-telemetry'} max-w-[560px] text-left w-full`}>
              {blockedMessage}
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="accent" onClick={onGoSettings}>
                前往系统设置
              </Button>
              <Button size="sm" variant="outline" onClick={() => void load(true)}>
                ↻ 重试
              </Button>
            </div>
          </div>
        ) : items.length === 0 ? (
          <div className="min-h-[240px] py-12 px-4 text-center flex items-center justify-center border border-[var(--border)] bg-[var(--surface-2)]">
            <div className="text-[13px] text-[var(--text-3)]">
              {committedQuery ? '未找到匹配当前关键词的媒体库条目。' : '该媒体库暂无电影或剧集条目。'}
            </div>
          </div>
        ) : (
          <>
            <div
              className={`cm-poster-grid density-${cardDensity} transition-opacity duration-150 ${
                loading ? 'opacity-55 pointer-events-none' : ''
              }`}
            >
              {items.map(renderCard)}
            </div>

            <div className="flex items-center justify-center gap-2 mt-2 pt-3 border-t border-[var(--border)]">
              {totalPages <= 1 ? (
                <span className="ef-mono text-[12px] font-extrabold px-3.5 py-1.5 bg-[var(--surface-2)] border border-[var(--border-strong)] text-[var(--text)]">
                  PAGE 1 / 1 · {data?.total ?? items.length} 部
                </span>
              ) : (
                <>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={page <= 1 || loading}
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
                    disabled={page >= totalPages || loading}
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
          </>
        )}
      </div>
    </Panel>
  );
}
