import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi } from '../api/client';
import type { BrowseLayout, DownloaderType, MediaServerType, PosterPageSize, SettingsData } from '../api/types';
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

interface SettingsPageProps {
  onSaved: () => void;
  onDisplayChanged?: (browseLayout: BrowseLayout, pageSize: PosterPageSize) => void;
  onLogout: () => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
}

type SectionKey = 'downloader' | 'proxy' | 'metadata' | 'policy' | 'organizer' | 'media_server' | 'ntfy';
type TemplateKey = 'tpl_movie' | 'tpl_series' | 'tpl_ova';

const DOWNLOADER_OPTIONS: Array<{ value: DownloaderType; label: string }> = [
  { value: 'qbittorrent', label: 'QBITTORRENT' },
  { value: 'transmission', label: 'TRANSMISSION' },
  { value: 'aria2', label: 'ARIA2' },
  { value: 'deluge', label: 'DELUGE' },
];

const MEDIA_SERVER_OPTIONS: Array<{ value: MediaServerType; label: string }> = [
  { value: 'emby', label: 'EMBY' },
  { value: 'jellyfin', label: 'JELLYFIN' },
];

const TEMPLATE_VARIABLES: Array<{
  token: string;
  label: string;
  desc: string;
  sample: string;
  scopes: TemplateKey[];
}> = [
  { token: '{year}', label: '发行年份', desc: '4 位发行或首播年份', sample: '2023', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{title}', label: '中文标题', desc: 'TMDB / BANGUMI 中文片名', sample: '葬送的芙莉莲', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{original_title}', label: '原始片名', desc: '作品原语言官方标题（日/英/中）', sample: '葬送のフリーレン', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{season_episode}', label: '标准季集号', desc: '合并格式 S01E12（快捷推荐）', sample: 'S01E12', scopes: ['tpl_series', 'tpl_ova'] },
  { token: '{season:02d}', label: '两位季号', desc: '补零两位季号', sample: '01', scopes: ['tpl_series', 'tpl_ova'] },
  { token: '{episode:02d}', label: '两位集号', desc: '补零两位集号', sample: '12', scopes: ['tpl_series', 'tpl_ova'] },
  { token: '{season}', label: '季号数字', desc: '不补零季号整数', sample: '1', scopes: ['tpl_series', 'tpl_ova'] },
  { token: '{episode}', label: '集号数字', desc: '不补零集号整数', sample: '12', scopes: ['tpl_series', 'tpl_ova'] },
  { token: '{resolution}', label: '视频分辨率', desc: '自动识别清晰度标识', sample: '2160P / 1080P', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{codec}', label: '视频编码', desc: '自动识别编码格式', sample: 'HEVC / AV1 / H264', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{subgroup}', label: '字幕组 / 发布组', desc: '来源字幕组或压制组名称', sample: 'ANi / LoliHouse', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{tmdb_id}', label: 'TMDB ID', desc: 'TMDB 媒体条目数字编号', sample: '157336', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
  { token: '{bgm_id}', label: 'BANGUMI ID', desc: 'BANGUMI 番剧条目数字编号', sample: '400602', scopes: ['tpl_movie', 'tpl_series', 'tpl_ova'] },
];

const TEMPLATE_TITLE_MAP: Record<TemplateKey, string> = {
  tpl_movie: '电影命名模板',
  tpl_series: '剧集命名模板',
  tpl_ova: 'OVA 命名模板',
};

export function SettingsPage({ onSaved, onDisplayChanged, onLogout, onDirtyChange }: SettingsPageProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [form, setForm] = useState<SettingsData | null>(null);
  const [saved, setSaved] = useState<SettingsData | null>(null);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [excludeText, setExcludeText] = useState('');
  const [savedExcludeText, setSavedExcludeText] = useState('');
  const [savingSection, setSavingSection] = useState<SectionKey | ''>('');
  const [testing, setTesting] = useState<string>('');

  const [varPickerTarget, setVarPickerTarget] = useState<TemplateKey | null>(null);
  const tplRefs = useRef<Record<TemplateKey, HTMLInputElement | null>>({
    tpl_movie: null,
    tpl_series: null,
    tpl_ova: null,
  });

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.getSettings();
      const kwStr = (res.settings.global_exclude_keywords || []).join(', ');
      setForm(res.settings);
      setSaved(res.settings);
      setPreviews(res.previews);
      setExcludeText(kwStr);
      setSavedExcludeText(kwStr);
      onDirtyChange(false);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  }, [toast, onDirtyChange]);

  useEffect(() => {
    void load();
  }, [load]);

  const dirtyDownloader = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.downloader_type !== saved.downloader_type ||
      form.qb_url !== saved.qb_url ||
      form.qb_category !== saved.qb_category ||
      form.qb_username !== saved.qb_username ||
      form.qb_password !== '' ||
      form.qb_save_root !== saved.qb_save_root ||
      form.qb_remote_root !== saved.qb_remote_root
    );
  }, [form, saved]);

  const dirtyProxy = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.proxy_enabled !== saved.proxy_enabled ||
      form.proxy_url !== saved.proxy_url ||
      form.tmdb_use_proxy !== saved.tmdb_use_proxy ||
      form.bgm_use_proxy !== saved.bgm_use_proxy
    );
  }, [form, saved]);

  const dirtyMetadata = useMemo(() => {
    if (!form || !saved) return false;
    return form.tmdb_api_key !== '' || form.bgm_token !== '';
  }, [form, saved]);

  const dirtyPolicy = useMemo(() => {
    if (!form || !saved) return false;
    return form.stalled_days !== saved.stalled_days || excludeText !== savedExcludeText;
  }, [form, saved, excludeText, savedExcludeText]);

  const dirtyOrganizer = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.organize_keep_subtitles !== saved.organize_keep_subtitles ||
      form.organize_overwrite !== saved.organize_overwrite ||
      form.dir_movie !== saved.dir_movie ||
      form.dir_tv !== saved.dir_tv ||
      form.dir_anime !== saved.dir_anime ||
      form.tpl_movie !== saved.tpl_movie ||
      form.tpl_series !== saved.tpl_series ||
      form.tpl_ova !== saved.tpl_ova
    );
  }, [form, saved]);

  const dirtyMediaServer = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.media_server_type !== saved.media_server_type ||
      form.media_server_url !== saved.media_server_url ||
      form.media_server_api_key !== ''
    );
  }, [form, saved]);

  const dirtyNtfy = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.ntfy_enabled !== saved.ntfy_enabled ||
      form.ntfy_url !== saved.ntfy_url ||
      form.ntfy_topic !== saved.ntfy_topic ||
      form.ntfy_token !== ''
    );
  }, [form, saved]);

  const anyDirty =
    dirtyDownloader ||
    dirtyProxy ||
    dirtyMetadata ||
    dirtyPolicy ||
    dirtyOrganizer ||
    dirtyMediaServer ||
    dirtyNtfy;

  useEffect(() => {
    onDirtyChange(anyDirty);
    if (!anyDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [anyDirty, onDirtyChange]);

  useEffect(() => {
    return () => onDirtyChange(false);
  }, [onDirtyChange]);

  const patch = <K extends keyof SettingsData>(key: K, val: SettingsData[K]) => {
    setForm(prev => (prev ? { ...prev, [key]: val } : prev));
  };

  const handleUpdateDisplay = async (next: Partial<Pick<SettingsData, 'browse_layout' | 'page_size'>>) => {
    if (!form) return;
    const nextLayout: BrowseLayout = next.browse_layout || form.browse_layout || 'pagination';
    const nextSize: PosterPageSize = next.page_size || form.page_size || 30;
    setForm(prev => (prev ? { ...prev, browse_layout: nextLayout, page_size: nextSize } : prev));
    onDisplayChanged?.(nextLayout, nextSize);
    try {
      const res = await cinemaApi.saveSettings({
        browse_layout: nextLayout,
        page_size: nextSize,
      });
      setSaved(prev =>
        prev
          ? { ...prev, browse_layout: res.settings.browse_layout, page_size: res.settings.page_size }
          : res.settings,
      );
      onSaved();
      toast('界面显示设置已保存');
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const insertVariable = (token: string) => {
    if (!varPickerTarget || !form) return;
    const key = varPickerTarget;
    const current = String(form[key] || '');
    const inputEl = tplRefs.current[key];
    let nextVal = current + token;
    if (inputEl && typeof inputEl.selectionStart === 'number' && typeof inputEl.selectionEnd === 'number') {
      const start = inputEl.selectionStart;
      const end = inputEl.selectionEnd;
      nextVal = current.slice(0, start) + token + current.slice(end);
    }
    patch(key, nextVal as never);
    toast(`已插入变量 ${token} 至${TEMPLATE_TITLE_MAP[key]}`);
  };

  const refreshPreview = async () => {
    if (!form) return;
    try {
      const res = await cinemaApi.previewTemplates({
        dir_movie: form.dir_movie,
        dir_tv: form.dir_tv,
        dir_anime: form.dir_anime,
        tpl_movie: form.tpl_movie,
        tpl_series: form.tpl_series,
        tpl_ova: form.tpl_ova,
      });
      setPreviews(res.previews);
      toast('模板预览已刷新');
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const saveSection = async (section: SectionKey, payload: Partial<SettingsData>, okMsg: string) => {
    setSavingSection(section);
    try {
      const res = await cinemaApi.saveSettings(payload);
      const nextSaved = res.settings;
      const nextKwStr = (nextSaved.global_exclude_keywords || []).join(', ');
      setSaved(nextSaved);
      setPreviews(res.previews);
      setForm(prev => {
        if (!prev) return nextSaved;
        const merged = { ...prev };
        for (const k of Object.keys(payload) as Array<keyof SettingsData>) {
          merged[k] = nextSaved[k] as never;
        }
        merged.qb_password_set = nextSaved.qb_password_set;
        merged.tmdb_api_key_set = nextSaved.tmdb_api_key_set;
        merged.bgm_token_set = nextSaved.bgm_token_set;
        merged.media_server_api_key_set = nextSaved.media_server_api_key_set;
        merged.ntfy_token_set = nextSaved.ntfy_token_set;
        return merged;
      });
      if (section === 'policy') {
        setExcludeText(nextKwStr);
        setSavedExcludeText(nextKwStr);
      }
      onSaved();
      toast(okMsg);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingSection('');
    }
  };

  const runTest = async (kind: 'qb' | 'tmdb' | 'bgm' | 'media_server' | 'ntfy') => {
    setTesting(kind);
    try {
      const fn =
        kind === 'qb'
          ? cinemaApi.testQb
          : kind === 'tmdb'
            ? cinemaApi.testTmdb
            : kind === 'bgm'
              ? cinemaApi.testBgm
              : kind === 'media_server'
                ? cinemaApi.testMediaServer
                : cinemaApi.testNtfy;
      const res = await fn();
      toast(res.message);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setTesting('');
    }
  };

  const handleLogoutClick = async () => {
    const ok = await confirm({
      title: '退出当前登录',
      message: '确认退出管理员会话并返回登录门禁？',
      confirmLabel: '确认退出',
      danger: true,
    });
    if (ok) await onLogout();
  };

  if (!form) {
    return (
      <section className="ef-anim-page w-full py-16 text-center ef-mono text-[12px] text-[var(--text-3)]">
        正在加载系统设置...
      </section>
    );
  }

  const dlType = form.downloader_type || 'qbittorrent';
  const dlLabel = DOWNLOADER_OPTIONS.find(d => d.value === dlType)?.label || 'QBITTORRENT';
  const msType = form.media_server_type || 'emby';

  return (
    <section className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner
        kicker="CHANNEL 05 // SETTINGS"
        title="SETTINGS // 系统设置"
        desc="分板块管理下载器接入、网络代理、元数据接口、停更过滤策略、命名模板、媒体服务器与 NTFY 通知。"
        actions={
          <Button size="sm" variant="danger" onClick={() => void handleLogoutClick()}>
            退出当前登录
          </Button>
        }
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard label="DOWNLOADER // 下载器" value={dlLabel} sub={form.qb_url ? '已配置服务地址' : '尚未配置地址'} />
        <KpiCard label="MEDIA SERVER // 媒体库" value={form.media_server_url && form.media_server_api_key_set ? msType.toUpperCase() : 'UNSET'} sub="EMBY / JELLYFIN 库内核查" accentGreen />
        <KpiCard label="PROXY // 网络代理" value={form.proxy_enabled ? 'ENABLED' : 'DIRECT'} sub="外网索引与元数据路由" />
        <KpiCard label="NOTIFY // 推送通知" value={form.ntfy_enabled ? 'ENABLED' : 'OFF'} sub="NTFY 精简卡片通知" accentGreen />
      </div>

      {/* Row 0: 01 Display Preferences (aligned with VOICE HUB, instant save) */}
      <Panel
        className="cm-panel"
        idx="01"
        title="DISPLAY // 影视库显示设置"
        tag={form.browse_layout === 'waterfall' ? 'WATERFALL' : `${form.page_size || 30} / PAGE`}
        tagTone="ok"
      >
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
          <PrefRow
            title="浏览布局模式"
            desc="选择电影、剧集与动画频道海报目录的浏览方式，切换后立即生效。"
            control={
              <OptionGroup
                value={form.browse_layout || 'pagination'}
                onChange={v => void handleUpdateDisplay({ browse_layout: v as BrowseLayout })}
                options={[
                  { value: 'pagination', label: '翻页' },
                  { value: 'waterfall', label: '瀑布流' },
                ]}
              />
            }
          />
          <PrefRow
            title="每页显示海报数量"
            desc="控制翻页模式的单页海报数量，瀑布流模式下同样作为每批追加数量。"
            control={
              <OptionGroup
                value={(form.page_size || 30) as PosterPageSize}
                onChange={v => void handleUpdateDisplay({ page_size: v as PosterPageSize })}
                options={[
                  { value: 30 as const, label: '30' },
                  { value: 50 as const, label: '50' },
                  { value: 80 as const, label: '80' },
                  { value: 100 as const, label: '100' },
                ]}
              />
            }
          />
        </div>
      </Panel>

      {/* Row 1: 02 Downloader + 03 Proxy */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 items-start">
        <Panel
          className="cm-panel"
          idx="02"
          title="DOWNLOADER // 下载器设置"
          tag={dirtyDownloader ? 'UNSAVED' : dlLabel}
          tagTone={dirtyDownloader ? 'warn' : 'ok'}
          headRight={
            <Button size="sm" variant="topbar" disabled={testing === 'qb'} onClick={() => void runTest('qb')}>
              {testing === 'qb' ? '检测中...' : '▶ 测试连接'}
            </Button>
          }
        >
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">CLIENT // 下载器类型</span>
              <OptionGroup
                options={DOWNLOADER_OPTIONS}
                value={dlType}
                onChange={v => patch('downloader_type', v as DownloaderType)}
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field
                label={
                  dlType === 'aria2'
                    ? 'RPC URL // ARIA2 JSON-RPC 地址'
                    : dlType === 'transmission'
                      ? 'RPC URL // TRANSMISSION 地址'
                      : dlType === 'deluge'
                        ? 'WEBUI URL // DELUGE WEBUI 地址'
                        : 'WEBUI URL // QBITTORRENT 地址'
                }
                value={form.qb_url}
                onChange={e => patch('qb_url', e.target.value)}
                hint="填写可从本容器直连访问的下载器接口地址。"
              />

              {(dlType === 'qbittorrent' || dlType === 'transmission') && (
                <Field
                  label={dlType === 'transmission' ? 'LABEL // 统一下载标签' : 'CATEGORY // 统一下载分类'}
                  value={form.qb_category}
                  onChange={e => patch('qb_category', e.target.value)}
                  hint="由本终端推送的任务统一附带该标识。"
                />
              )}

              {(dlType === 'qbittorrent' || dlType === 'transmission') && (
                <Field
                  label="USERNAME // 登录账号"
                  value={form.qb_username}
                  onChange={e => patch('qb_username', e.target.value)}
                />
              )}

              <Field
                label={dlType === 'aria2' ? 'RPC SECRET // 访问密钥' : 'PASSWORD // 登录密码'}
                passwordToggle
                value={form.qb_password}
                onChange={e => patch('qb_password', e.target.value)}
                hint={form.qb_password_set ? '当前已保存密钥，留空则保持不变。' : '填写对应下载器登录凭据。'}
              />

              <Field
                label="LOCAL DOWNLOADS // 本容器下载目录"
                value={form.qb_save_root}
                onChange={e => patch('qb_save_root', e.target.value)}
                hint="本容器内读取已完成文件的下载根目录。"
              />
              <Field
                label="REMOTE DOWNLOADS // 下载器侧目录"
                value={form.qb_remote_root}
                onChange={e => patch('qb_remote_root', e.target.value)}
                hint="与本容器挂载一致时保持相同即可。"
              />
            </div>

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              <span className={`ef-mono text-[11px] font-bold ${dirtyDownloader ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
                {dirtyDownloader ? '存在未保存的下载器改动。' : '下载器配置已同步。'}
              </span>
              <Button
                size="sm"
                variant="accent"
                disabled={savingSection === 'downloader' || !dirtyDownloader}
                onClick={() =>
                  void saveSection(
                    'downloader',
                    {
                      downloader_type: form.downloader_type,
                      qb_url: form.qb_url,
                      qb_category: form.qb_category,
                      qb_username: form.qb_username,
                      qb_password: form.qb_password,
                      qb_save_root: form.qb_save_root,
                      qb_remote_root: form.qb_remote_root,
                    },
                    '下载器配置已保存',
                  )
                }
              >
                {savingSection === 'downloader' ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        </Panel>

        <Panel
          className="cm-panel"
          idx="03"
          title="PROXY // 网络代理设置"
          tag={dirtyProxy ? 'UNSAVED' : form.proxy_enabled ? 'ENABLED' : 'OFF'}
          tagTone={dirtyProxy ? 'warn' : form.proxy_enabled ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <PrefRow
              title="启用全局 HTTP 代理"
              desc={
                <>
                  <div>开启：允许索引器、TMDB 与 BANGUMI 按需经代理访问。</div>
                  <div>关闭：全部外网请求直连发出。</div>
                </>
              }
              control={<Switch checked={form.proxy_enabled} onCheckedChange={v => patch('proxy_enabled', v)} />}
            />

            <Field
              label="PROXY URL // 代理服务地址"
              value={form.proxy_url}
              onChange={e => patch('proxy_url', e.target.value)}
              hint="填写 HTTP 代理完整地址与端口。"
            />

            <PrefRow
              title="TMDB 请求走代理"
              desc={
                <>
                  <div>开启：TMDB 元数据与官方海报经代理拉取。</div>
                  <div>关闭：直连 TMDB 官方接口。</div>
                </>
              }
              control={<Switch checked={form.tmdb_use_proxy} onCheckedChange={v => patch('tmdb_use_proxy', v)} />}
            />

            <PrefRow
              title="BANGUMI 请求走代理"
              desc={
                <>
                  <div>开启：BANGUMI 接口与番剧封面经代理拉取。</div>
                  <div>关闭：直连 BANGUMI 官方接口。</div>
                </>
              }
              control={<Switch checked={form.bgm_use_proxy} onCheckedChange={v => patch('bgm_use_proxy', v)} />}
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              <span className={`ef-mono text-[11px] font-bold ${dirtyProxy ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
                {dirtyProxy ? '存在未保存的网络代理改动。' : '网络代理配置已同步。'}
              </span>
              <Button
                size="sm"
                variant="accent"
                disabled={savingSection === 'proxy' || !dirtyProxy}
                onClick={() =>
                  void saveSection(
                    'proxy',
                    {
                      proxy_enabled: form.proxy_enabled,
                      proxy_url: form.proxy_url,
                      tmdb_use_proxy: form.tmdb_use_proxy,
                      bgm_use_proxy: form.bgm_use_proxy,
                    },
                    '网络代理配置已保存',
                  )
                }
              >
                {savingSection === 'proxy' ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        </Panel>
      </div>

      {/* Row 2: 04 Metadata + 05 Policy */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 items-start">
        <Panel
          className="cm-panel"
          idx="04"
          title="METADATA // 元数据接口"
          tag={dirtyMetadata ? 'UNSAVED' : 'SYNCED'}
          tagTone={dirtyMetadata ? 'warn' : 'ok'}
          headRight={
            <div className="flex items-center gap-1.5">
              <Button size="sm" variant="topbar" disabled={testing === 'tmdb'} onClick={() => void runTest('tmdb')}>
                {testing === 'tmdb' ? '检测中...' : '▶ 测试 TMDB'}
              </Button>
              <Button size="sm" variant="topbar" disabled={testing === 'bgm'} onClick={() => void runTest('bgm')}>
                {testing === 'bgm' ? '检测中...' : '▶ 测试 BANGUMI'}
              </Button>
            </div>
          }
        >
          <div className="flex flex-col gap-3">
            <Field
              label="TMDB API KEY // 影视接口密钥"
              passwordToggle
              value={form.tmdb_api_key}
              onChange={e => patch('tmdb_api_key', e.target.value)}
              hint={form.tmdb_api_key_set ? '当前已配置密钥，留空则保持不变。支持 V3 KEY 或 V4 TOKEN。' : '用于电影、剧集榜单及当季动画官方海报补全。'}
            />
            <Field
              label="BANGUMI TOKEN // 番剧访问令牌（可选）"
              passwordToggle
              value={form.bgm_token}
              onChange={e => patch('bgm_token', e.target.value)}
              hint={form.bgm_token_set ? '当前已保存令牌，留空则保持不变。' : '留空也可匿名访问公开新番表与榜单。'}
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              <span className={`ef-mono text-[11px] font-bold ${dirtyMetadata ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
                {dirtyMetadata ? '存在未保存的元数据密钥改动。' : '元数据接口已同步。'}
              </span>
              <Button
                size="sm"
                variant="accent"
                disabled={savingSection === 'metadata' || !dirtyMetadata}
                onClick={() =>
                  void saveSection(
                    'metadata',
                    {
                      tmdb_api_key: form.tmdb_api_key,
                      bgm_token: form.bgm_token,
                    },
                    '元数据配置已保存',
                  )
                }
              >
                {savingSection === 'metadata' ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        </Panel>

        <Panel
          className="cm-panel"
          idx="05"
          title="POLICY // 停更与过滤策略"
          tag={dirtyPolicy ? 'UNSAVED' : 'SYNCED'}
          tagTone={dirtyPolicy ? 'warn' : 'ok'}
        >
          <div className="flex flex-col gap-3">
            <Field
              label="STALLED DAYS // 疑似停更判定天数"
              type="number"
              min={3}
              max={90}
              value={form.stalled_days}
              onChange={e => patch('stalled_days', Math.max(3, Number(e.target.value) || 14))}
              hint="连载剧集与动画超过该天数未检出新集时归入疑似停更列表。"
            />
            <Field
              label="EXCLUDE KEYWORDS // 全局种子排除词"
              value={excludeText}
              onChange={e => setExcludeText(e.target.value)}
              hint="多个关键词使用英文逗号分隔，命中后自动从检索结果排除。"
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              <span className={`ef-mono text-[11px] font-bold ${dirtyPolicy ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
                {dirtyPolicy ? '存在未保存的策略改动。' : '停更与过滤策略已同步。'}
              </span>
              <Button
                size="sm"
                variant="accent"
                disabled={savingSection === 'policy' || !dirtyPolicy}
                onClick={() => {
                  const keywords = excludeText
                    .split(/[,，\n]/)
                    .map(s => s.trim())
                    .filter(Boolean);
                  void saveSection(
                    'policy',
                    {
                      stalled_days: form.stalled_days,
                      global_exclude_keywords: keywords,
                    },
                    '停更与过滤策略已保存',
                  );
                }}
              >
                {savingSection === 'policy' ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        </Panel>
      </div>

      {/* Row 3: 06 Unified Library Dirs & 3 Naming Templates */}
      <Panel
        className="cm-panel"
        idx="06"
        title="TEMPLATES // 入库目录与命名模板"
        tag={dirtyOrganizer ? 'UNSAVED' : 'SYNCED'}
        tagTone={dirtyOrganizer ? 'warn' : 'ok'}
        headRight={
          <Button size="sm" variant="topbar" onClick={() => void refreshPreview()}>
            ↻ 预览模板输出
          </Button>
        }
      >
        <div className="flex flex-col gap-3.5">
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <PrefRow
              title="同步迁移外挂字幕"
              desc={
                <>
                  <div>开启：自动匹配并重命名同集 .ASS/.SRT/.VTT/.SUP 外挂字幕一并迁移。</div>
                  <div>关闭：仅迁移主视频文件。</div>
                </>
              }
              control={<Switch checked={form.organize_keep_subtitles} onCheckedChange={v => patch('organize_keep_subtitles', v)} />}
            />
            <PrefRow
              title="覆盖同名已存在文件"
              desc={
                <>
                  <div>开启：目标路径已存在同名文件时执行覆盖替换。</div>
                  <div>关闭：跳过已存在文件避免重复覆盖。</div>
                </>
              }
              control={<Switch checked={form.organize_overwrite} onCheckedChange={v => patch('organize_overwrite', v)} />}
            />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3 pt-2 border-t border-[var(--border)]">
            <Field
              label="FILM DIR // 电影与剧场版目录"
              value={form.dir_movie}
              onChange={e => patch('dir_movie', e.target.value)}
              className="ef-mono text-[12.5px]"
              hint="电影与动画剧场版迁移根目录。"
            />
            <Field
              label="DRAMA DIR // 剧集目录"
              value={form.dir_tv}
              onChange={e => patch('dir_tv', e.target.value)}
              className="ef-mono text-[12.5px]"
              hint="电视剧迁移根目录。"
            />
            <Field
              label="ANIME DIR // 动画与 OVA 目录"
              value={form.dir_anime}
              onChange={e => patch('dir_anime', e.target.value)}
              className="ef-mono text-[12.5px]"
              hint="动画 TV 与 OVA 迁移根目录。"
            />
          </div>

          <div className="flex flex-col gap-3.5 pt-2 border-t border-[var(--border)]">
            {(
              [
                {
                  key: 'tpl_movie' as TemplateKey,
                  title: '电影命名模板',
                  defaultTpl: '{year}-{original_title}',
                  hint: '电影与动画剧场版共用此命名模板。',
                  previewRows: [
                    previews.movie ? `电影: ${previews.movie}` : '',
                    previews.anime_movie ? `剧场版: ${previews.anime_movie}` : '',
                  ].filter(Boolean),
                },
                {
                  key: 'tpl_series' as TemplateKey,
                  title: '剧集命名模板',
                  defaultTpl: '{year}-{original_title}/S{season:02d}E{episode:02d}',
                  hint: '电视剧与动画 TV 番剧共用此命名模板。',
                  previewRows: [
                    previews.tv ? `剧集: ${previews.tv}` : '',
                    previews.anime_tv ? `动画 TV: ${previews.anime_tv}` : '',
                  ].filter(Boolean),
                },
                {
                  key: 'tpl_ova' as TemplateKey,
                  title: 'OVA 命名模板',
                  defaultTpl: '{year}-{original_title}/S00E{episode:02d}',
                  hint: '单独控制动画 OVA / OAD / 特别篇输出命名规则。',
                  previewRows: previews.anime_ova ? [`动画 OVA: ${previews.anime_ova}`] : [],
                },
              ]
            ).map(item => (
              <div key={item.key} className="flex flex-col gap-1.5">
                <span className="text-[12.5px] font-bold text-[var(--text)]">{item.title}</span>
                <div className="flex items-stretch gap-2">
                  <input
                    ref={el => {
                      tplRefs.current[item.key] = el;
                    }}
                    type="text"
                    value={String(form[item.key] || '')}
                    onChange={e => patch(item.key, e.target.value as never)}
                    className="ef-mono flex-1 min-w-0 px-3 py-2 border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)] text-[12.5px] outline-none focus:border-[var(--accent-ui)]"
                  />
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setVarPickerTarget(item.key)}
                    className="shrink-0"
                  >
                    选择变量
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={String(form[item.key] || '').trim() === item.defaultTpl}
                    onClick={() => {
                      patch(item.key, item.defaultTpl as never);
                      toast(`${item.title}已恢复默认`);
                    }}
                    className="shrink-0"
                  >
                    恢复默认
                  </Button>
                </div>
                <div className="text-[11.5px] text-[var(--text-3)]">{item.hint}</div>
                {item.previewRows.length > 0 && (
                  <div className="ef-mono text-[11px] text-[var(--ok)] px-2.5 py-1.5 bg-[var(--surface-2)] border border-[var(--border)] flex flex-col gap-0.5 break-all">
                    {item.previewRows.map(r => (
                      <div key={r}>{r}</div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
            <span className={`ef-mono text-[11px] font-bold ${dirtyOrganizer ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
              {dirtyOrganizer ? '存在未保存的入库目录与命名模板改动。' : '入库目录与命名模板已同步。'}
            </span>
            <Button
              size="sm"
              variant="accent"
              disabled={savingSection === 'organizer' || !dirtyOrganizer}
              onClick={() =>
                void saveSection(
                  'organizer',
                  {
                    organize_keep_subtitles: form.organize_keep_subtitles,
                    organize_overwrite: form.organize_overwrite,
                    dir_movie: form.dir_movie,
                    dir_tv: form.dir_tv,
                    dir_anime: form.dir_anime,
                    tpl_movie: form.tpl_movie,
                    tpl_series: form.tpl_series,
                    tpl_ova: form.tpl_ova,
                  },
                  '入库目录与命名模板已保存',
                )
              }
            >
              {savingSection === 'organizer' ? '保存中...' : '保存'}
            </Button>
          </div>
        </div>
      </Panel>

      {/* Row 4: 07 Media Server (Emby/Jellyfin) + 08 NTFY Push */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 items-start">
        <Panel
          className="cm-panel"
          idx="07"
          title="MEDIA SERVER // 媒体库接口"
          tag={dirtyMediaServer ? 'UNSAVED' : form.media_server_url ? msType.toUpperCase() : 'UNSET'}
          tagTone={dirtyMediaServer ? 'warn' : form.media_server_url ? 'ok' : ''}
          headRight={
            <Button size="sm" variant="topbar" disabled={testing === 'media_server'} onClick={() => void runTest('media_server')}>
              {testing === 'media_server' ? '检测中...' : '▶ 测试连接'}
            </Button>
          }
        >
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">SERVER TYPE // 服务器类型</span>
              <OptionGroup
                options={MEDIA_SERVER_OPTIONS}
                value={msType}
                onChange={v => patch('media_server_type', v as MediaServerType)}
              />
            </div>

            <Field
              label="SERVER URL // 服务地址"
              value={form.media_server_url}
              onChange={e => patch('media_server_url', e.target.value)}
              hint="填写 EMBY 或 JELLYFIN 内网地址，用于实时检测库内影片与剧集集数是否齐全。"
            />
            <Field
              label="API KEY // 接口密钥"
              passwordToggle
              value={form.media_server_api_key}
              onChange={e => patch('media_server_api_key', e.target.value)}
              hint={form.media_server_api_key_set ? '当前已保存 API KEY，留空则保持不变。' : '在媒体服务器后台「高级 → API 密钥」生成。'}
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              <span className={`ef-mono text-[11px] font-bold ${dirtyMediaServer ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
                {dirtyMediaServer ? '存在未保存的媒体库接口改动。' : '媒体库接口配置已同步。'}
              </span>
              <Button
                size="sm"
                variant="accent"
                disabled={savingSection === 'media_server' || !dirtyMediaServer}
                onClick={() =>
                  void saveSection(
                    'media_server',
                    {
                      media_server_type: form.media_server_type,
                      media_server_url: form.media_server_url,
                      media_server_api_key: form.media_server_api_key,
                    },
                    '媒体库接口配置已保存',
                  )
                }
              >
                {savingSection === 'media_server' ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        </Panel>

        <Panel
          className="cm-panel"
          idx="08"
          title="NTFY // 通知推送设置"
          tag={dirtyNtfy ? 'UNSAVED' : form.ntfy_enabled ? 'ENABLED' : 'OFF'}
          tagTone={dirtyNtfy ? 'warn' : form.ntfy_enabled ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <PrefRow
              title="启用 NTFY 推送通知"
              desc={
                <>
                  <div>开启：电影出源、订阅命中与入库完成时推送精简通知卡片。</div>
                  <div>关闭：静默运行不发送外部通知。</div>
                </>
              }
              control={<Switch checked={form.ntfy_enabled} onCheckedChange={v => patch('ntfy_enabled', v)} />}
            />
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field
                label="NTFY URL // 通知服务地址"
                value={form.ntfy_url}
                onChange={e => patch('ntfy_url', e.target.value)}
              />
              <Field
                label="NTFY TOPIC // 推送话题名"
                value={form.ntfy_topic}
                onChange={e => patch('ntfy_topic', e.target.value)}
              />
            </div>
            <Field
              label="NTFY TOKEN // 访问令牌（可选）"
              passwordToggle
              value={form.ntfy_token}
              onChange={e => patch('ntfy_token', e.target.value)}
              hint={form.ntfy_token_set ? '当前已保存令牌，留空则保持不变。' : '公开话题可留空。'}
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              <span className={`ef-mono text-[11px] font-bold ${dirtyNtfy ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
                {dirtyNtfy ? '存在未保存的通知推送配置改动。' : '通知推送配置已同步。'}
              </span>
              <div className="flex items-center gap-2">
                <Button size="sm" variant="outline" disabled={testing === 'ntfy'} onClick={() => void runTest('ntfy')}>
                  {testing === 'ntfy' ? '发送中...' : '发送测试通知'}
                </Button>
                <Button
                  size="sm"
                  variant="accent"
                  disabled={savingSection === 'ntfy' || !dirtyNtfy}
                  onClick={() =>
                    void saveSection(
                      'ntfy',
                      {
                        ntfy_enabled: form.ntfy_enabled,
                        ntfy_url: form.ntfy_url,
                        ntfy_topic: form.ntfy_topic,
                        ntfy_token: form.ntfy_token,
                      },
                      'NTFY 通知推送配置已保存',
                    )
                  }
                >
                  {savingSection === 'ntfy' ? '保存中...' : '保存'}
                </Button>
              </div>
            </div>
          </div>
        </Panel>
      </div>

      {/* Template Variables Picker Modal */}
      <Modal
        open={varPickerTarget !== null}
        onClose={() => setVarPickerTarget(null)}
        title={varPickerTarget ? `VARIABLES // ${TEMPLATE_TITLE_MAP[varPickerTarget]}可用变量` : 'VARIABLES'}
        kicker="CLICK TO INSERT INTO TEMPLATE"
        size="md"
      >
        <div className="flex flex-col gap-2.5">
          <div className="text-[12px] text-[var(--text-2)]">
            点击任意变量卡片即可直接插入当前命名模板输入框；文件扩展名及字幕语言后缀自动沿用原下载文件，无需手写。
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 max-h-[420px] overflow-y-auto pr-1">
            {TEMPLATE_VARIABLES.filter(v => !varPickerTarget || v.scopes.includes(varPickerTarget)).map(v => (
              <button
                key={v.token}
                type="button"
                onClick={() => insertVariable(v.token)}
                className="ef-pressable p-2.5 text-left bg-[var(--surface-2)] border border-[var(--border-strong)] hover:border-[var(--accent-ui)] hover:bg-[var(--surface-3)] cursor-pointer flex flex-col gap-1 transition-colors"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="ef-mono text-[12.5px] font-extrabold text-[var(--accent-tag-fg)]">
                    {v.token}
                  </span>
                  <span className="text-[11.5px] font-bold text-[var(--text)]">{v.label}</span>
                </div>
                <div className="text-[11px] text-[var(--text-2)]">{v.desc}</div>
                <div className="ef-mono text-[10.5px] text-[var(--ok)]">→ {v.sample}</div>
              </button>
            ))}
          </div>
        </div>
      </Modal>
    </section>
  );
}
