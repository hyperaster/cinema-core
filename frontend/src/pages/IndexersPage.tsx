import { useCallback, useEffect, useMemo, useState } from 'react';
import { cinemaApi } from '../api/client';
import type {
  IndexerAdapter,
  IndexerItem,
  IndexerPayload,
  MediaType,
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
  const [loadError, setLoadError] = useState('');
  const [testingId, setTestingId] = useState(0);
  const [testingAll, setTestingAll] = useState(false);

  // Add / Edit modal
  const [modalOpen, setModalOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState<IndexerPayload>(EMPTY_DRAFT);
  const [saving, setSaving] = useState(false);
  const [testingDraft, setTestingDraft] = useState(false);
  const [draftTestMsg, setDraftTestMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.listIndexers();
      setItems(res.items);
      setLoadError('');
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setLoadError(message);
      toast(message);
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
      api_key: it.api_key || '',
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
      const existing = editingId !== null ? items.find(it => it.id === editingId) : undefined;
      const draftForTest =
        editingId !== null &&
        existing?.api_key &&
        draft.adapter_type === 'torznab' &&
        !draft.api_key?.trim() &&
        !draft.clear_api_key
          ? { ...draft, api_key: existing.api_key, clear_api_key: false }
          : draft;
      const res = await cinemaApi.testIndexerDraft(draftForTest);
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

  const handleTestAll = async () => {
    setTestingAll(true);
    try {
      const res = await cinemaApi.testAllIndexers();
      if (res.total === 0) {
        toast('暂无已启用的索引器可测速');
      } else {
        toast(`全部测速完成：${res.passed}/${res.total} 个站点连通正常${res.failed > 0 ? `，${res.failed} 个异常` : ''}`);
      }
      await load();
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setTestingAll(false);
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

  const enabledList = items.filter(i => i.enabled);
  const okList = enabledList.filter(i => i.last_status === 'ok');
  const movieCnt = enabledList.filter(i => i.categories.includes('movie')).length;
  const tvCnt = enabledList.filter(i => i.categories.includes('tv')).length;
  const animeCnt = enabledList.filter(i => i.categories.includes('anime')).length;
  const editingHasSavedKey =
    editingId !== null && Boolean(items.find(it => it.id === editingId)?.api_key_set);

  return (
    <section className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner
        kicker="CHANNEL 04 // INDEXERS"
        title="INDEXERS // 资源索引站"
        desc="以声明式 YAML 规则、通用 RSS 与 TORZNAB 适配器灵活增删资源站，按电影、电视剧与动画片分类路由检索。"
        actions={
          <div className="flex items-center gap-2 flex-wrap">
            <Button
              size="md"
              variant="outline"
              disabled={testingAll || enabledList.length === 0}
              onClick={() => void handleTestAll()}
            >
              {testingAll ? '测速中...' : '▶ 全部测速'}
            </Button>
            <Button size="md" variant="accent" onClick={openCreate}>
              + 添加索引器
            </Button>
          </div>
        }
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard label="ENABLED // 已启用站点" value={`${enabledList.length} / ${items.length}`} sub={`健康连通 ${okList.length} 个`} tone="default" />
        <KpiCard label="MOVIES // 电影索引" value={movieCnt} sub="参与电影频道检索" tone="default" />
        <KpiCard label="SERIES // 电视剧索引" value={tvCnt} sub="参与剧集频道检索与订阅" tone="default" />
        <KpiCard label="ANIME // 动画片索引" value={animeCnt} sub="参与动画频道检索与追番" tone="default" />
      </div>

      {/* Indexers List: strictly ordered top-to-bottom by Movie -> TV -> Anime */}
      <Panel
        className="cm-panel"
        idx="01"
        title="SOURCES // 索引器列表"
        tag={`${enabledList.length} / ${items.length} ENABLED`}
        tagTone={okList.length === enabledList.length && enabledList.length > 0 ? 'ok' : ''}
      >
        {!loading && loadError && sortedItems.length > 0 && (
          <div className="mb-2.5 flex items-center justify-between gap-2 px-3 py-2 bg-[var(--warn-bg)] border border-[var(--warn)]/50 text-[12px] text-[var(--warn)]">
            <span className="min-w-0 break-all">索引器列表刷新失败：{loadError}</span>
            <Button size="sm" variant="outline" onClick={() => void load()}>
              ↻ 重试
            </Button>
          </div>
        )}
        {loading ? (
          <div className="py-10 text-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">正在加载索引器列表...</div>
        ) : loadError && sortedItems.length === 0 ? (
          <div className="py-12 px-4 text-center flex flex-col items-center gap-3 bg-[var(--surface-2)] border border-[var(--danger)]/50">
            <div className="text-[14px] font-extrabold text-[var(--danger)]">索引器列表加载失败</div>
            <p className="m-0 max-w-[520px] text-[12.5px] text-[var(--text-2)] break-all">{loadError}</p>
            <Button size="sm" variant="outline" onClick={() => void load()}>
              ↻ 重试
            </Button>
          </div>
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
            <Button size="md" variant="outline" disabled={testingDraft} onClick={() => void handleTestDraft()}>
              {testingDraft ? '测试中...' : '▶ 测试连接'}
            </Button>
            <div className="flex items-center gap-2">
              <Button size="md" variant="outline" onClick={() => setModalOpen(false)}>
                取消
              </Button>
              <Button size="md" variant="accent" disabled={saving} onClick={() => void handleSave()}>
                {saving ? '保存中...' : 'APPLY // 保存'}
              </Button>
            </div>
          </div>
        }
      >
        <div className="flex flex-col gap-3.5">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field
              label="索引器名称"
              value={draft.name}
              onChange={e => setDraft(p => ({ ...p, name: e.target.value }))}
              hint="用于在列表中唯一标识该资源站。"
            />
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">接入协议类型</span>
              <OptionGroup
                size="md"
                options={ADAPTER_OPTIONS}
                value={draft.adapter_type}
                onChange={v => setDraft(p => ({ ...p, adapter_type: v as IndexerAdapter }))}
              />
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="text-[12.5px] font-bold text-[var(--text)]">适用媒体分类</span>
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
                        ? 'ef-active-accent bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] border-[var(--accent-ui)]'
                        : 'bg-[var(--surface-2)] text-[var(--text-2)] border-[var(--border-strong)] hover:border-[var(--accent-ui)]'
                    }`}
                  >
                    {c.label}
                  </button>
                );
              })}
            </div>
            <div className="text-[11.5px] text-[var(--text-2)]">
              各频道检索与订阅调度仅调用选中的对应分类索引器（支持多选）。
            </div>
          </div>

          {draft.adapter_type === 'rss' && (
            <Field
              label="订阅源地址"
              value={draft.rss_url}
              onChange={e => setDraft(p => ({ ...p, rss_url: e.target.value }))}
              hint="填写完整 RSS/ATOM 地址，支持在地址中使用 {query} 占位符传递检索关键词。"
            />
          )}

          {draft.adapter_type === 'torznab' && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field
                label="接口服务地址"
                value={draft.base_url}
                onChange={e => setDraft(p => ({ ...p, base_url: e.target.value }))}
                hint="填写标准 TORZNAB API 入口地址。"
              />
              <Field
                label="接口访问密钥"
                optional
                passwordToggle
                disabled={Boolean(draft.clear_api_key)}
                value={draft.api_key || ''}
                onChange={e => setDraft(p => ({ ...p, api_key: e.target.value, clear_api_key: false }))}
                hint={
                  draft.clear_api_key
                    ? '保存后将清除已有访问密钥。'
                    : '留空则保持原有密钥不变，公开免密钥源可不填。'
                }
              />
            </div>
          )}

          {draft.adapter_type === 'torznab' && editingHasSavedKey && (
            <PrefRow
              title="清除访问密钥"
              desc={
                <>
                  <div>开启：保存后移除该索引器已存密钥。</div>
                  <div>关闭：保留原密钥，或输入新密钥替换。</div>
                </>
              }
              control={
                <Switch
                  checked={Boolean(draft.clear_api_key)}
                  onCheckedChange={v =>
                    setDraft(p => ({
                      ...p,
                      clear_api_key: v,
                      api_key: v ? '' : p.api_key,
                    }))
                  }
                />
              }
            />
          )}

          {draft.adapter_type === 'yaml' && (
            <div className="flex flex-col gap-2.5">
              <Field
                label="站点根地址"
                optional
                value={draft.base_url}
                onChange={e => setDraft(p => ({ ...p, base_url: e.target.value }))}
                hint="若留空则读取下方 YAML 规则中定义的站点根地址。"
              />
              <div className="flex flex-col gap-1.5">
                <span className="text-[12.5px] font-bold text-[var(--text)]">站点解析规则</span>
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
                label="检索优先级"
                type="number"
                value={draft.priority}
                onChange={e => setDraft(p => ({ ...p, priority: Number(e.target.value) || 50 }))}
                hint="同分类内数值越小越靠前。"
              />
              <Field
                label="超时秒数"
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
