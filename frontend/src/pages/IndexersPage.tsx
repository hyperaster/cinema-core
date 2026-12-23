import { useCallback, useEffect, useMemo, useState } from 'react';
import { cinemaApi } from '../api/client';
import type {
  IndexerAdapter,
  IndexerItem,
  IndexerPayload,
  MediaType,
  TorrentResult,
} from '../api/types';
import {
  Button,
  Field,
  HeroBanner,
  KpiCard,
  Modal,
  OptionGroup,
  Panel,
  PrefRow,
  Switch,
  useDialog,
  useToast,
} from '../components/endfield';

const CAT_META: Array<{ id: MediaType; label: string }> = [
  { id: 'movie', label: '电影' },
  { id: 'tv', label: '电视剧' },
  { id: 'anime', label: '动画片' },
];

const ADAPTER_OPTIONS = [
  { value: 'rss', label: 'RSS 订阅源' },
  { value: 'torznab', label: 'TORZNAB 接口' },
  { value: 'yaml', label: 'YAML 规则站' },
];

const EMPTY_DRAFT: IndexerPayload = {
  name: '',
  adapter_type: 'rss',
  enabled: true,
  categories: ['movie'],
  base_url: '',
  api_key: '',
  rss_url: '',
  yaml_content: '',
  use_proxy: false,
  priority: 50,
  timeout_sec: 20,
};

function fmtSize(bytes: number): string {
  if (!bytes) return '-';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024).toFixed(0)} KB`;
}

function catOrderRank(cats: MediaType[]): number {
  const hasM = cats.includes('movie');
  const hasT = cats.includes('tv');
  const hasA = cats.includes('anime');
  if (hasM && !hasT && !hasA) return 0;
  if (hasM && hasT && !hasA) return 1;
  if (!hasM && hasT && !hasA) return 2;
  if (hasM || hasT) return 3;
  return 4;
}

export function IndexersPage({ onChanged }: { onChanged: () => void }) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [items, setItems] = useState<IndexerItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [testingId, setTestingId] = useState(0);

  // Add / Edit modal
  const [modalOpen, setModalOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState<IndexerPayload>(EMPTY_DRAFT);
  const [saving, setSaving] = useState(false);
  const [testingDraft, setTestingDraft] = useState(false);
  const [draftTestMsg, setDraftTestMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // Quick search test
  const [searchQ, setSearchQ] = useState('');
  const [searchCat, setSearchCat] = useState<string>('');
  const [searching, setSearching] = useState(false);
  const [searchRes, setSearchRes] = useState<TorrentResult[]>([]);
  const [searchNote, setSearchNote] = useState('');

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.listIndexers();
      setItems(res.items);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load]);

  // Sort strictly top-to-bottom: 电影 -> 电视剧 -> 动画片
  const sortedItems = useMemo(
    () =>
      [...items].sort((a, b) => {
        const ra = catOrderRank(a.categories);
        const rb = catOrderRank(b.categories);
        if (ra !== rb) return ra - rb;
        if (a.priority !== b.priority) return a.priority - b.priority;
        return a.id - b.id;
      }),
    [items],
  );

  const openCreate = () => {
    setEditingId(null);
    setDraft({ ...EMPTY_DRAFT, categories: ['movie'] });
    setDraftTestMsg(null);
    setModalOpen(true);
  };

  const openEdit = (it: IndexerItem) => {
    setEditingId(it.id);
    setDraft({
      name: it.name,
      adapter_type: it.adapter_type,
      enabled: it.enabled,
      categories: [...it.categories],
      base_url: it.base_url,
      api_key: '',
      rss_url: it.rss_url,
      yaml_content: it.yaml_content,
      use_proxy: it.use_proxy,
      priority: it.priority,
      timeout_sec: it.timeout_sec,
    });
    setDraftTestMsg(null);
    setModalOpen(true);
  };

  const toggleDraftCategory = (cat: MediaType) => {
    setDraft(prev => {
      const exists = prev.categories.includes(cat);
      const next = exists ? prev.categories.filter(c => c !== cat) : [...prev.categories, cat];
      return { ...prev, categories: next.length ? next : [cat] };
    });
  };

  const handleTestDraft = async () => {
    setTestingDraft(true);
    setDraftTestMsg(null);
    try {
      const res = await cinemaApi.testIndexerDraft(draft);
      setDraftTestMsg({
        ok: res.ok,
        text: `${res.message} (${res.latency_ms} MS)`,
      });
    } catch (e) {
      setDraftTestMsg({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setTestingDraft(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      if (editingId === null) {
        await cinemaApi.createIndexer(draft);
        toast('索引器已添加');
      } else {
        await cinemaApi.updateIndexer(editingId, draft);
        toast('索引器配置已更新');
      }
      setModalOpen(false);
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async (it: IndexerItem, next: boolean) => {
    try {
      await cinemaApi.updateIndexer(it.id, { enabled: next });
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const handleTestOne = async (it: IndexerItem) => {
    setTestingId(it.id);
    try {
      const res = await cinemaApi.testIndexer(it.id);
      toast(`${it.name}: ${res.message} (${res.latency_ms} MS)`);
      await load();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setTestingId(0);
    }
  };

  const handleDelete = async (it: IndexerItem) => {
    const ok = await confirm({
      title: '删除索引器',
      message: `确认永久删除索引器「${it.name}」？删除后对应频道将不再从该源检索资源。`,
      confirmLabel: '确认删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await cinemaApi.deleteIndexer(it.id);
      toast('索引器已删除');
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const handleQuickSearch = async () => {
    if (!searchQ.trim()) {
      toast('请输入检索关键词');
      return;
    }
    setSearching(true);
    setSearchNote('');
    try {
      const res = await cinemaApi.searchIndexers({
        query: searchQ.trim(),
        media_type: searchCat as MediaType | '',
      });
      setSearchRes(res.results);
      if (res.message) {
        setSearchNote(res.message);
      } else {
        const okCnt = res.stats.filter(s => s.ok).length;
        setSearchNote(`查询 ${res.stats.length} 站（${okCnt} 成功），返回 ${res.results.length} 条结果`);
      }
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSearching(false);
    }
  };

  const enabledList = items.filter(i => i.enabled);
  const okList = enabledList.filter(i => i.last_status === 'ok');
  const movieCnt = enabledList.filter(i => i.categories.includes('movie')).length;
  const tvCnt = enabledList.filter(i => i.categories.includes('tv')).length;
  const animeCnt = enabledList.filter(i => i.categories.includes('anime')).length;

  return (
    <section className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner
        kicker="CHANNEL 04 // INDEXERS"
        title="INDEXERS // 索引管理"
        desc="以声明式 YAML 规则、通用 RSS 与 TORZNAB 适配器灵活增删资源站，按电影、电视剧与动画片分类路由检索。"
        actions={
          <Button size="sm" variant="accent" onClick={openCreate}>
            + 添加索引器
          </Button>
        }
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard label="ENABLED // 已启用站点" value={`${enabledList.length} / ${items.length}`} sub={`健康连通 ${okList.length} 个`} />
        <KpiCard label="MOVIES // 电影索引" value={movieCnt} sub="参与电影频道检索" accentGreen />
        <KpiCard label="SERIES // 电视剧索引" value={tvCnt} sub="参与剧集频道检索与订阅" />
        <KpiCard label="ANIME // 动画片索引" value={animeCnt} sub="参与动画频道检索与追番" accentGreen />
      </div>

      {/* Indexers List: strictly ordered top-to-bottom by Movie -> TV -> Anime */}
      <Panel idx="01" title="SOURCES // 已配置索引器列表" tag={`${items.length} SOURCES`}>
        {loading ? (
          <div className="py-10 text-center ef-mono text-[12px] text-[var(--text-3)]">正在加载索引器列表...</div>
        ) : sortedItems.length === 0 ? (
          <div className="py-12 px-4 text-center flex flex-col items-center gap-3 bg-[var(--surface-2)] border border-[var(--border)]">
            <div className="text-[14px] font-extrabold text-[var(--text)]">尚未添加任何索引器</div>
            <p className="m-0 max-w-[520px] text-[12.5px] text-[var(--text-2)]">
              请点击下方按钮按需添加 RSS 订阅源、TORZNAB 接口或自定义 YAML 站点规则，并勾选其所属媒体分类。
            </p>
            <Button size="sm" variant="accent" onClick={openCreate}>
              + 添加索引器
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            {sortedItems.map(it => {
              const stColor =
                it.last_status === 'ok'
                  ? 'text-[var(--ok)] border-[var(--ok)]'
                  : it.last_status === 'error'
                    ? 'text-[var(--danger)] border-[var(--danger)]'
                    : 'text-[var(--text-3)] border-[var(--border)]';
              const activeCats = CAT_META.filter(c => it.categories.includes(c.id));
              return (
                <div
                  key={it.id}
                  className="ef-chamfer-card px-3.5 py-3 bg-[var(--surface-2)] border border-[var(--border)] hover:border-[var(--accent-ui)] transition-colors flex flex-col gap-2"
                >
                  <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-2.5">
                    {/* Left: Category Tags + Site Name + Adapter + URL */}
                    <div className="min-w-0 flex-1 flex flex-col gap-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <div className="flex items-center gap-1 shrink-0">
                          {activeCats.map(c => (
                            <span
                              key={c.id}
                              className="text-[11px] font-extrabold px-2 py-0.5 bg-[var(--accent-ui)] text-[var(--accent-ui-ink)]"
                            >
                              {c.label}
                            </span>
                          ))}
                        </div>
                        <span className="text-[14px] font-extrabold text-[var(--text)] truncate">
                          {it.name}
                        </span>
                        <span className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-[var(--surface-3)] text-[var(--text-2)] uppercase">
                          {it.adapter_type}
                        </span>
                        {it.use_proxy && (
                          <span className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-[var(--surface)] text-[var(--text-3)] border border-[var(--border)]">
                            PROXY
                          </span>
                        )}
                        <span className={`ef-mono text-[10px] font-bold px-1.5 py-0.5 border ${stColor}`}>
                          {it.last_status === 'ok'
                            ? `OK · ${it.last_latency_ms} MS`
                            : it.last_status === 'error'
                              ? 'ERROR'
                              : 'IDLE'}
                        </span>
                      </div>
                      <div className="ef-mono text-[11px] text-[var(--text-3)] truncate">
                        {it.adapter_type === 'rss' ? it.rss_url : it.base_url || 'YAML 规则内定义地址'}
                      </div>
                    </div>

                    {/* Right: Actions + Switch */}
                    <div className="flex items-center gap-2 flex-wrap shrink-0">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={testingId === it.id}
                        onClick={() => void handleTestOne(it)}
                      >
                        {testingId === it.id ? '测速中...' : '▶ 测速'}
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => openEdit(it)}>
                        编辑
                      </Button>
                      <Button size="sm" variant="danger" onClick={() => void handleDelete(it)}>
                        删除
                      </Button>
                      <Switch checked={it.enabled} onCheckedChange={v => void handleToggleEnabled(it, v)} />
                    </div>
                  </div>

                  {it.last_status === 'error' && it.last_error && (
                    <div className="ef-mono text-[11px] text-[var(--danger)] break-all pt-1 border-t border-[var(--border)]">
                      {it.last_error}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Panel>

      {/* Quick Verification Search */}
      <Panel idx="02" title="PROBE // 索引器联合检索验证" tag={`${searchRes.length} HITS`}>
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <OptionGroup
              options={[
                { value: '', label: '全部分类' },
                { value: 'movie', label: '电影' },
                { value: 'tv', label: '电视剧' },
                { value: 'anime', label: '动画片' },
              ]}
              value={searchCat}
              onChange={setSearchCat}
            />
            <div className="relative flex-1 min-w-[200px]">
              <input
                type="text"
                value={searchQ}
                onChange={e => setSearchQ(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter') void handleQuickSearch();
                }}
                placeholder="输入片名或关键词验证索引器返回"
                className="w-full px-3 py-1.5 pr-7 border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)] text-[13px] outline-none focus:border-[var(--accent-ui)]"
              />
              {searchQ && (
                <button
                  type="button"
                  onClick={() => setSearchQ('')}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-[12px] text-[var(--text-3)] bg-transparent border-0 cursor-pointer"
                >
                  ✕
                </button>
              )}
            </div>
            <Button size="sm" variant="accent" disabled={searching} onClick={() => void handleQuickSearch()}>
              {searching ? '检索中...' : '▶ 测试检索'}
            </Button>
          </div>
          {searchNote && <div className="ef-mono text-[11.5px] text-[var(--text-2)]">{searchNote}</div>}

          {searchRes.length > 0 && (
            <div className="border border-[var(--border)] bg-[var(--surface-2)] max-h-[280px] overflow-y-auto divide-y divide-[var(--border)]">
              {searchRes.slice(0, 30).map((r, i) => (
                <div key={`${r.indexer_id}-${i}`} className="px-3 py-2 flex items-center justify-between gap-2 text-[12.5px]">
                  <div className="min-w-0 flex-1 truncate font-semibold text-[var(--text)]">{r.title}</div>
                  <div className="ef-mono text-[11px] text-[var(--text-2)] shrink-0 flex items-center gap-2">
                    <span>{r.indexer_name}</span>
                    <span>{fmtSize(r.size_bytes)}</span>
                    <span className="text-[var(--ok)]">S:{r.seeders}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </Panel>

      {/* Add / Edit Modal */}
      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editingId === null ? 'ADD // 新增索引器' : 'EDIT // 编辑索引器'}
        kicker="INDEXER CONFIGURATION"
        size="lg"
        dismissOnBackdrop={false}
        footer={
          <div className="w-full flex items-center justify-between gap-2 flex-wrap">
            <Button size="sm" variant="outline" disabled={testingDraft} onClick={() => void handleTestDraft()}>
              {testingDraft ? '测试中...' : '▶ 测试连通性'}
            </Button>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" onClick={() => setModalOpen(false)}>
                取消
              </Button>
              <Button size="sm" variant="accent" disabled={saving} onClick={() => void handleSave()}>
                {saving ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        }
      >
        <div className="flex flex-col gap-3.5">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field
              label="NAME // 索引器名称"
              value={draft.name}
              onChange={e => setDraft(p => ({ ...p, name: e.target.value }))}
              hint="用于在列表中唯一标识该资源站。"
            />
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">ADAPTER // 接入协议</span>
              <OptionGroup
                options={ADAPTER_OPTIONS}
                value={draft.adapter_type}
                onChange={v => setDraft(p => ({ ...p, adapter_type: v as IndexerAdapter }))}
              />
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="text-[12.5px] font-bold text-[var(--text)]">CATEGORIES // 适用媒体分类（可多选）</span>
            <div className="flex items-center gap-2 flex-wrap">
              {CAT_META.map(c => {
                const active = draft.categories.includes(c.id);
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => toggleDraftCategory(c.id)}
                    className={`ef-pressable px-3 py-1.5 text-[12.5px] font-extrabold border cursor-pointer transition-colors ${
                      active
                        ? 'bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] border-[var(--accent-ui)]'
                        : 'bg-[var(--surface-2)] text-[var(--text-2)] border-[var(--border-strong)] hover:border-[var(--accent-ui)]'
                    }`}
                  >
                    {active ? '✓ ' : ''}
                    {c.label}
                  </button>
                );
              })}
            </div>
            <div className="text-[11.5px] text-[var(--text-2)]">
              各频道检索与订阅调度仅调用勾选了对应分类的索引器。
            </div>
          </div>

          {draft.adapter_type === 'rss' && (
            <Field
              label="RSS URL // 订阅源地址"
              value={draft.rss_url}
              onChange={e => setDraft(p => ({ ...p, rss_url: e.target.value }))}
              hint="填写完整 RSS/ATOM 地址，支持在地址中使用 {query} 占位符传递检索关键词。"
            />
          )}

          {draft.adapter_type === 'torznab' && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field
                label="ENDPOINT // TORZNAB 接口地址"
                value={draft.base_url}
                onChange={e => setDraft(p => ({ ...p, base_url: e.target.value }))}
                hint="填写标准 TORZNAB API 入口地址。"
              />
              <Field
                label="API KEY // 接口密钥"
                passwordToggle
                value={draft.api_key || ''}
                onChange={e => setDraft(p => ({ ...p, api_key: e.target.value }))}
                hint="留空则保持原有密钥不变，公开免密钥源可不填。"
              />
            </div>
          )}

          {draft.adapter_type === 'yaml' && (
            <div className="flex flex-col gap-2.5">
              <Field
                label="BASE URL // 站点根地址（可选覆盖）"
                value={draft.base_url}
                onChange={e => setDraft(p => ({ ...p, base_url: e.target.value }))}
                hint="若留空则读取下方 YAML 规则中的 base_url 字段。"
              />
              <div className="flex flex-col gap-1.5">
                <span className="text-[12.5px] font-bold text-[var(--text)]">YAML DEFINITION // 站点解析规则</span>
                <textarea
                  rows={12}
                  value={draft.yaml_content}
                  onChange={e => setDraft(p => ({ ...p, yaml_content: e.target.value }))}
                  spellCheck={false}
                  className="ef-mono w-full p-3 border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)] text-[12px] leading-relaxed outline-none focus:border-[var(--accent-ui)]"
                />
                <div className="text-[11.5px] text-[var(--text-2)]">
                  支持 HTML、JSON 与 XML 响应模式及 CSS / XPATH 选择器，完整语法请参阅项目仓库 README 文档。
                </div>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <PrefRow
              title="经代理访问"
              desc={
                <>
                  <div>开启：通过系统设置中的 HTTP 代理发起站点请求。</div>
                  <div>关闭：直接从宿主机网络请求该索引站点。</div>
                </>
              }
              control={<Switch checked={draft.use_proxy} onCheckedChange={v => setDraft(p => ({ ...p, use_proxy: v }))} />}
            />
            <div className="grid grid-cols-2 gap-2">
              <Field
                label="优先级"
                type="number"
                value={draft.priority}
                onChange={e => setDraft(p => ({ ...p, priority: Number(e.target.value) || 50 }))}
                hint="同分类内数值越小越靠前。"
              />
              <Field
                label="超时 (S)"
                type="number"
                min={5}
                max={90}
                value={draft.timeout_sec}
                onChange={e => setDraft(p => ({ ...p, timeout_sec: Number(e.target.value) || 20 }))}
                hint="单次请求上限。"
              />
            </div>
          </div>

          {draftTestMsg && (
            <div className={`ef-telemetry ${draftTestMsg.ok ? 'ok' : 'err'}`}>{draftTestMsg.text}</div>
          )}
        </div>
      </Modal>
    </section>
  );
}
