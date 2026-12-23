import { useCallback, useEffect, useMemo, useState } from 'react';
import { cinemaApi } from '../api/client';
import type { SettingsData } from '../api/types';
import {
  Button,
  Field,
  HeroBanner,
  KpiCard,
  Panel,
  PrefRow,
  Switch,
  useDialog,
  useToast,
} from '../components/endfield';

interface SettingsPageProps {
  onSaved: () => void;
  onLogout: () => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
}

type SectionKey = 'downloader' | 'metadata' | 'organizer' | 'policy' | 'ntfy';

export function SettingsPage({ onSaved, onLogout, onDirtyChange }: SettingsPageProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [form, setForm] = useState<SettingsData | null>(null);
  const [saved, setSaved] = useState<SettingsData | null>(null);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [excludeText, setExcludeText] = useState('');
  const [savedExcludeText, setSavedExcludeText] = useState('');
  const [savingSection, setSavingSection] = useState<SectionKey | ''>('');
  const [testing, setTesting] = useState<string>('');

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
      form.qb_url !== saved.qb_url ||
      form.qb_category !== saved.qb_category ||
      form.qb_username !== saved.qb_username ||
      form.qb_password !== '' ||
      form.qb_save_root !== saved.qb_save_root ||
      form.qb_remote_root !== saved.qb_remote_root ||
      form.proxy_enabled !== saved.proxy_enabled ||
      form.proxy_url !== saved.proxy_url
    );
  }, [form, saved]);

  const dirtyMetadata = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.tmdb_api_key !== '' ||
      form.bgm_token !== '' ||
      form.tmdb_use_proxy !== saved.tmdb_use_proxy ||
      form.bgm_use_proxy !== saved.bgm_use_proxy
    );
  }, [form, saved]);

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

  const dirtyPolicy = useMemo(() => {
    if (!form || !saved) return false;
    return form.stalled_days !== saved.stalled_days || excludeText !== savedExcludeText;
  }, [form, saved, excludeText, savedExcludeText]);

  const dirtyNtfy = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.ntfy_enabled !== saved.ntfy_enabled ||
      form.ntfy_url !== saved.ntfy_url ||
      form.ntfy_topic !== saved.ntfy_topic ||
      form.ntfy_token !== ''
    );
  }, [form, saved]);

  const anyDirty = dirtyDownloader || dirtyMetadata || dirtyOrganizer || dirtyPolicy || dirtyNtfy;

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

  const runTest = async (kind: 'qb' | 'tmdb' | 'bgm' | 'ntfy') => {
    setTesting(kind);
    try {
      const fn =
        kind === 'qb'
          ? cinemaApi.testQb
          : kind === 'tmdb'
            ? cinemaApi.testTmdb
            : kind === 'bgm'
              ? cinemaApi.testBgm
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

  return (
    <section className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner
        kicker="CHANNEL 05 // SETTINGS"
        title="SETTINGS // 系统设置"
        desc="分模块管理下载器、网络代理、元数据、三合一命名迁移模板、停更过滤策略与 NTFY 推送通知。"
        actions={
          <Button size="sm" variant="danger" onClick={() => void handleLogoutClick()}>
            退出当前登录
          </Button>
        }
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard label="DOWNLOADER // 下载器" value={form.qb_url ? 'CONFIGURED' : 'UNSET'} sub="QBITTORRENT WEBAPI" />
        <KpiCard label="TMDB // 影视元数据" value={form.tmdb_api_key_set ? 'READY' : 'UNSET'} sub="电影与剧集分类榜单" accentGreen />
        <KpiCard label="ORGANIZE // 入库方式" value="MIGRATE" sub="专用目录下载验证后迁移入库" />
        <KpiCard label="NOTIFY // 通知状态" value={form.ntfy_enabled ? 'ENABLED' : 'OFF'} sub="NTFY 精简推送" accentGreen />
      </div>

      {/* 01 // Downloader & Proxy */}
      <Panel
        idx="01"
        title="DOWNLOADER & PROXY // 下载器与网络代理"
        tag={dirtyDownloader ? 'UNSAVED' : 'SYNCED'}
        tagTone={dirtyDownloader ? 'warn' : 'ok'}
        headRight={
          <Button size="sm" variant="topbar" disabled={testing === 'qb'} onClick={() => void runTest('qb')}>
            {testing === 'qb' ? '检测中...' : '▶ 测试下载器'}
          </Button>
        }
      >
        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <Field
              label="QBITTORRENT URL // 下载器地址"
              value={form.qb_url}
              onChange={e => patch('qb_url', e.target.value)}
              hint="填写可从本容器直连访问的 QBITTORRENT WEBUI 地址。"
            />
            <Field
              label="CATEGORY // 统一下载分类"
              value={form.qb_category}
              onChange={e => patch('qb_category', e.target.value)}
              hint="由本终端推送的种子统一附带该分类标识。"
            />
            <Field
              label="USERNAME // 登录账号"
              value={form.qb_username}
              onChange={e => patch('qb_username', e.target.value)}
            />
            <Field
              label="PASSWORD // 登录密码"
              passwordToggle
              value={form.qb_password}
              onChange={e => patch('qb_password', e.target.value)}
              hint={form.qb_password_set ? '当前已保存密码，留空则保持不变。' : '输入下载器登录密码。'}
            />
            <Field
              label="LOCAL DOWNLOADS // 专用下载目录（本容器路径）"
              value={form.qb_save_root}
              onChange={e => patch('qb_save_root', e.target.value)}
              hint="任务先下载至此专用目录，校验完成后重命名并迁移至目标媒体库。"
            />
            <Field
              label="REMOTE DOWNLOADS // 下载器侧路径前缀"
              value={form.qb_remote_root}
              onChange={e => patch('qb_remote_root', e.target.value)}
              hint="若下载器容器与本容器挂载路径一致，保持相同即可。"
            />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3 pt-2 border-t border-[var(--border)]">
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
          </div>

          <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
            <span className={`ef-mono text-[11px] font-bold ${dirtyDownloader ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
              {dirtyDownloader ? '存在未保存的下载器与代理改动。' : '下载器与代理配置已同步。'}
            </span>
            <Button
              size="sm"
              variant="accent"
              disabled={savingSection === 'downloader' || !dirtyDownloader}
              onClick={() =>
                void saveSection(
                  'downloader',
                  {
                    qb_url: form.qb_url,
                    qb_category: form.qb_category,
                    qb_username: form.qb_username,
                    qb_password: form.qb_password,
                    qb_save_root: form.qb_save_root,
                    qb_remote_root: form.qb_remote_root,
                    proxy_enabled: form.proxy_enabled,
                    proxy_url: form.proxy_url,
                  },
                  '下载器与代理配置已保存',
                )
              }
            >
              {savingSection === 'downloader' ? '保存中...' : '保存'}
            </Button>
          </div>
        </div>
      </Panel>

      {/* 02 // Metadata Providers */}
      <Panel
        idx="02"
        title="METADATA // TMDB 与 BANGUMI 元数据"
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
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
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
            <PrefRow
              title="TMDB 请求走代理"
              desc={
                <>
                  <div>开启：TMDB 元数据与海报经已启用的 HTTP 代理拉取。</div>
                  <div>关闭：直连 TMDB 官方接口。</div>
                </>
              }
              control={<Switch checked={form.tmdb_use_proxy} onCheckedChange={v => patch('tmdb_use_proxy', v)} />}
            />
            <PrefRow
              title="BANGUMI 请求走代理"
              desc={
                <>
                  <div>开启：BANGUMI 接口与封面经已启用的 HTTP 代理拉取。</div>
                  <div>关闭：直连 BANGUMI 官方接口。</div>
                </>
              }
              control={<Switch checked={form.bgm_use_proxy} onCheckedChange={v => patch('bgm_use_proxy', v)} />}
            />
          </div>

          <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
            <span className={`ef-mono text-[11px] font-bold ${dirtyMetadata ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
              {dirtyMetadata ? '存在未保存的元数据配置改动。' : '元数据配置已同步。'}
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
                    tmdb_use_proxy: form.tmdb_use_proxy,
                    bgm_use_proxy: form.bgm_use_proxy,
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

      {/* 03 // Unified Organizer & 3 Simplified Naming Templates */}
      <Panel
        idx="03"
        title="ORGANIZER // 入库目录与命名模板"
        tag={dirtyOrganizer ? 'UNSAVED' : 'SYNCED'}
        tagTone={dirtyOrganizer ? 'warn' : 'ok'}
        headRight={
          <Button size="sm" variant="topbar" onClick={() => void refreshPreview()}>
            ↻ 预览模板输出
          </Button>
        }
      >
        <div className="flex flex-col gap-3">
          <div className="ef-telemetry">
            统一入库流程：下载至专用下载目录 → 完成后核验文件 → 按下方目录与命名模板重命名迁移入库（并自动清理空下载子目录）。
          </div>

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
              label="FILM DIR // 电影与动画剧场版目录"
              value={form.dir_movie}
              onChange={e => patch('dir_movie', e.target.value)}
              className="ef-mono text-[12.5px]"
              hint="电影与动画剧场版统一迁移至此根目录。"
            />
            <Field
              label="DRAMA DIR // 电视剧目录"
              value={form.dir_tv}
              onChange={e => patch('dir_tv', e.target.value)}
              className="ef-mono text-[12.5px]"
              hint="电视剧迁移目标根目录。"
            />
            <Field
              label="ANIME DIR // 动画番剧与 OVA 目录"
              value={form.dir_anime}
              onChange={e => patch('dir_anime', e.target.value)}
              className="ef-mono text-[12.5px]"
              hint="动画 TV 与 OVA 迁移目标根目录。"
            />
          </div>

          <div className="flex flex-col gap-3 pt-2 border-t border-[var(--border)]">
            <div className="flex flex-col gap-1">
              <Field
                label="FILM TEMPLATE // 电影与动画剧场版命名模板"
                value={form.tpl_movie}
                onChange={e => patch('tpl_movie', e.target.value)}
                hint="电影与动画剧场版共用此命名模板。可用变量：{title}、{original_title}、{year}、{ext}。"
                className="ef-mono text-[12.5px]"
              />
              {(previews.movie || previews.anime_movie) && (
                <div className="ef-mono text-[11px] text-[var(--ok)] px-2.5 py-1.5 bg-[var(--surface-2)] border border-[var(--border)] flex flex-col gap-0.5 break-all">
                  {previews.movie && <div>电影: {previews.movie}</div>}
                  {previews.anime_movie && <div>剧场版: {previews.anime_movie}</div>}
                </div>
              )}
            </div>

            <div className="flex flex-col gap-1">
              <Field
                label="SERIES TEMPLATE // 电视剧与动画番剧命名模板"
                value={form.tpl_series}
                onChange={e => patch('tpl_series', e.target.value)}
                hint="电视剧与动画 TV 番剧共用此命名模板。可用变量：{title}、{original_title}、{year}、{season:02d}、{episode:02d}、{ext}。"
                className="ef-mono text-[12.5px]"
              />
              {(previews.tv || previews.anime_tv) && (
                <div className="ef-mono text-[11px] text-[var(--ok)] px-2.5 py-1.5 bg-[var(--surface-2)] border border-[var(--border)] flex flex-col gap-0.5 break-all">
                  {previews.tv && <div>电视剧: {previews.tv}</div>}
                  {previews.anime_tv && <div>动画 TV: {previews.anime_tv}</div>}
                </div>
              )}
            </div>

            <div className="flex flex-col gap-1">
              <Field
                label="OVA TEMPLATE // 动画 OVA 独立命名模板"
                value={form.tpl_ova}
                onChange={e => patch('tpl_ova', e.target.value)}
                hint="单独控制动画 OVA / OAD / 特别篇输出路径与命名规则。"
                className="ef-mono text-[12.5px]"
              />
              {previews.anime_ova && (
                <div className="ef-mono text-[11px] text-[var(--ok)] px-2.5 py-1.5 bg-[var(--surface-2)] border border-[var(--border)] break-all">
                  动画 OVA: {previews.anime_ova}
                </div>
              )}
            </div>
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

      {/* 04 // Stalled & Filter Policy (Separated from NTFY) */}
      <Panel
        idx="04"
        title="POLICY // 停更与过滤策略"
        tag={dirtyPolicy ? 'UNSAVED' : 'SYNCED'}
        tagTone={dirtyPolicy ? 'warn' : 'ok'}
      >
        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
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
          </div>

          <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
            <span className={`ef-mono text-[11px] font-bold ${dirtyPolicy ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
              {dirtyPolicy ? '存在未保存的停更与过滤策略改动。' : '停更与过滤策略已同步。'}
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

      {/* 05 // NTFY Push Notification (Independent Panel) */}
      <Panel
        idx="05"
        title="NTFY // 通知推送设置"
        tag={dirtyNtfy ? 'UNSAVED' : form.ntfy_enabled ? 'ENABLED' : 'OFF'}
        tagTone={dirtyNtfy ? 'warn' : form.ntfy_enabled ? 'ok' : ''}
      >
        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <PrefRow
              title="启用 NTFY 推送通知"
              desc={
                <>
                  <div>开启：完成入库迁移或触发异常时推送精简通知卡片。</div>
                  <div>关闭：静默运行不发送外部通知。</div>
                </>
              }
              control={<Switch checked={form.ntfy_enabled} onCheckedChange={v => patch('ntfy_enabled', v)} />}
            />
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
            <Field
              label="NTFY TOKEN // 访问令牌（可选）"
              passwordToggle
              value={form.ntfy_token}
              onChange={e => patch('ntfy_token', e.target.value)}
              hint={form.ntfy_token_set ? '当前已保存令牌，留空则保持不变。' : '公开话题可留空。'}
            />
          </div>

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
    </section>
  );
}
