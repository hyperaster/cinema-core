import { useCallback, useEffect, useRef, useState } from 'react';
import { cinemaApi, posterProxyUrl } from '../../api/client';
import type { MediaItem, SubscriptionItem } from '../../api/types';
import { Button, OptionGroup, Panel, Switch, useDialog, useToast } from '../endfield';
import { SubscriptionModal } from './SubscriptionModal';

interface SubscriptionsPanelProps {
  mediaType: 'tv' | 'anime';
  refreshSignal: number;
  onChanged: () => void;
  onOpenPackDownload: (item: MediaItem) => void;
}

const STATUS_FILTERS = [
  { value: '', label: '全部' },
  { value: 'ongoing', label: '连载中' },
  { value: 'stalled', label: '疑似停更' },
  { value: 'completed', label: '已完结' },
  { value: 'paused', label: '已暂停' },
];

const KIND_FILTERS = [
  { value: '', label: '全部形态' },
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
  ongoing: { label: '连载中', cls: 'text-[var(--ok)] border-[var(--ok)]' },
  completed: { label: '已完结', cls: 'text-[var(--text-2)] border-[var(--border-strong)]' },
  paused: { label: '已暂停', cls: 'text-[var(--text-3)] border-[var(--border)]' },
};

export function SubscriptionsPanel({
  mediaType,
  refreshSignal,
  onChanged,
  onOpenPackDownload,
}: SubscriptionsPanelProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [allItems, setAllItems] = useState<SubscriptionItem[]>([]);
  const [stalledDays, setStalledDays] = useState(14);
  const [statusFilter, setStatusFilter] = useState('');
  const [kindFilter, setKindFilter] = useState('');
  const [loading, setLoading] = useState(true);
  const [checkingId, setCheckingId] = useState(0);
  const [checkingAll, setCheckingAll] = useState(false);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<SubscriptionItem | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.listSubscriptions({ media_type: mediaType });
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

  const filtered = allItems.filter(it => {
    if (kindFilter && it.anime_kind !== kindFilter) return false;
    if (statusFilter === 'stalled') return it.is_stalled;
    if (statusFilter && it.status !== statusFilter) return false;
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

  const handleCheckOne = async (sub: SubscriptionItem) => {
    setCheckingId(sub.id);
    try {
      const res = await cinemaApi.checkSubscription(sub.id);
      toast(`「${sub.title}」巡检完成：候选 ${res.candidates} 条，新推送 ${res.dispatched} 集`);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setCheckingId(0);
    }
  };

  const handleCheckAll = async () => {
    setCheckingAll(true);
    try {
      const res = await cinemaApi.checkAllSubscriptions(mediaType);
      toast(`巡检 ${res.checked} 部活跃订阅，推送 ${res.dispatched} 集新资源`);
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
      message: `确认删除「${sub.title}」的追更订阅？已入库的本地媒体文件不受影响。`,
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

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (!Array.isArray(parsed)) {
        toast('所选文件不是有效的 ANI-RSS 订阅 JSON 数组');
        return;
      }
      const res = await cinemaApi.importAnirss(parsed);
      toast(`导入完成：新增 ${res.imported} 部，跳过重复 ${res.skipped} 部`);
      await load();
      onChanged();
    } catch (err) {
      toast(err instanceof Error ? err.message : '导入 JSON 解析失败');
    }
  };

  const openPack = (sub: SubscriptionItem) => {
    onOpenPackDownload({
      source: sub.bgm_id ? 'bangumi' : 'tmdb',
      media_type: sub.media_type,
      anime_kind: sub.anime_kind,
      tmdb_id: sub.tmdb_id,
      bgm_id: sub.bgm_id,
      title: sub.title,
      original_title: sub.original_title,
      year: sub.year,
      release_date: '',
      rating: 0,
      overview: '',
      poster_url: sub.poster_url,
      seasons: [
        {
          season_number: sub.season || 1,
          name: `第 ${sub.season || 1} 季`,
          episode_count: sub.total_episodes || 0,
          air_date: '',
        },
      ],
    });
  };

  return (
    <div className="flex flex-col gap-4">
      <Panel
        idx="01"
        title={mediaType === 'anime' ? 'WATCHLIST // 我的追番与停更监控' : 'WATCHLIST // 我的剧集订阅与停更监控'}
        tag={stalledCount > 0 ? `疑似停更 ${stalledCount}` : `${allItems.length} SUBS`}
        tagTone={stalledCount > 0 ? 'warn' : ''}
        headRight={
          <div className="flex items-center gap-1.5 flex-wrap">
            {mediaType === 'anime' && (
              <>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".json,application/json"
                  className="hidden"
                  onChange={e => void handleImportFile(e)}
                />
                <Button size="sm" variant="topbar" onClick={() => fileInputRef.current?.click()}>
                  + 导入 ANI-RSS (.JSON)
                </Button>
              </>
            )}
            <Button size="sm" variant="topbar" disabled={checkingAll} onClick={() => void handleCheckAll()}>
              {checkingAll ? '巡检中...' : '↻ 立即巡检'}
            </Button>
            <Button
              size="sm"
              variant="accent"
              onClick={() => {
                setEditing(null);
                setModalOpen(true);
              }}
            >
              + 新建订阅
            </Button>
          </div>
        }
      >
        <div className="flex flex-col gap-3.5">
          {/* Filters */}
          <div className="flex items-center justify-between gap-2.5 flex-wrap">
            <OptionGroup
              options={STATUS_FILTERS.map(f => ({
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

          {loading ? (
            <div className="py-12 text-center ef-mono text-[12px] text-[var(--text-3)]">正在加载订阅列表...</div>
          ) : allItems.length === 0 ? (
            <div className="py-12 px-4 text-center flex flex-col items-center gap-3 bg-[var(--surface-2)] border border-[var(--border)]">
              <div className="text-[14px] font-extrabold text-[var(--text)]">尚无订阅记录</div>
              <p className="m-0 max-w-[500px] text-[12.5px] text-[var(--text-2)]">
                可前往「分类发现」点击任意作品一键订阅，或点击右上角手动新建订阅{mediaType === 'anime' ? '及导入 ANI-RSS 配置' : ''}。
              </p>
              <Button
                size="sm"
                variant="accent"
                onClick={() => {
                  setEditing(null);
                  setModalOpen(true);
                }}
              >
                + 新建订阅
              </Button>
            </div>
          ) : filtered.length === 0 ? (
            <div className="py-10 text-center flex flex-col items-center gap-2.5 bg-[var(--surface-2)] border border-[var(--border)]">
              <div className="text-[13px] text-[var(--text-2)]">当前筛选条件下暂无匹配订阅。</div>
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setStatusFilter('');
                  setKindFilter('');
                }}
              >
                重置筛选
              </Button>
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
              {filtered.map(sub => {
                const stMeta = STATUS_BADGE[sub.status] || STATUS_BADGE.ongoing;
                const pct =
                  sub.total_episodes > 0
                    ? Math.min(100, Math.round((sub.current_episode / sub.total_episodes) * 100))
                    : 0;
                return (
                  <div
                    key={sub.id}
                    className={`ef-chamfer-card p-3 bg-[var(--surface-2)] border flex gap-3 min-w-0 ${
                      sub.is_stalled ? 'border-[var(--warn)]' : 'border-[var(--border)]'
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
                          S{String(sub.season).padStart(2, '0')}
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
                        {sub.is_stalled && (
                          <span className="px-1.5 py-0.5 bg-[var(--warn)] text-[#181a1f] font-extrabold">
                            疑似停更 {sub.days_since_update} 天 (阈值 {stalledDays}D)
                          </span>
                        )}
                        {sub.anime_kind && KIND_TEXT[sub.anime_kind] && (
                          <span className="px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text)] font-bold">
                            {KIND_TEXT[sub.anime_kind]}
                          </span>
                        )}
                        <span className="px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-2)] border border-[var(--border)]">
                          S{String(sub.season).padStart(2, '0')}
                        </span>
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

                      <div className="flex items-center gap-2">
                        <div className="flex-1 h-1.5 bg-[var(--surface-3)] overflow-hidden">
                          <div className="h-full bg-[var(--ok)] transition-all" style={{ width: `${pct}%` }} />
                        </div>
                        <span className="ef-mono text-[11px] font-bold text-[var(--text-2)] tabular-nums shrink-0">
                          {sub.current_episode} / {sub.total_episodes || '?'} 集
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5 flex-wrap pt-1">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={checkingId === sub.id}
                          onClick={() => void handleCheckOne(sub)}
                        >
                          {checkingId === sub.id ? '检查中...' : '▶ 检查更新'}
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => openPack(sub)}>
                          整季下载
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
