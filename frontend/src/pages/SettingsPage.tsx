import { useCallback, useEffect, useState } from 'react';
import { cinemaApi } from '../api/client';
import type { SettingsData } from '../api/types';
import {
  Button,
  Field,
  HeroBanner,
  KpiCard,
  OptionGroup,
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

const TEMPLATE_META: Array<{ key: keyof SettingsData; label: string; hint: string }> = [
  { key: 'tpl_movie', label: 'MOVIE // 电影整理路径模板', hint: '支持变量：{title}、{original_title}、{year}、{ext}、{tmdb_id}。' },
  { key: 'tpl_tv', label: 'SERIES // 电视剧整理路径模板', hint: '支持变量：{title}、{original_title}、{year}、{season:02d}、{episode:02d}、{ext}。' },
  { key: 'tpl_anime_tv', label: 'ANIME TV // 动画 TV 番剧路径模板', hint: '用于连载或完结的常规 TV 番剧单集与整季批量整理。' },
  { key: 'tpl_anime_movie', label: 'ANIME FILM // 动画剧场版路径模板', hint: '独立区分动画剧场版，避免按季集规则误命名。' },
  { key: 'tpl_anime_ova', label: 'ANIME OVA // 动画 OVA 与特别篇路径模板', hint: '独立区分 OVA / OAD / 特别篇输出目录与命名规则。' },
];

export function SettingsPage({ onSaved, onLogout, onDirtyChange }: SettingsPageProps) {
  const { toast } = useToast();
  const { confirm } = useDialog();

  const [form, setForm] = useState<SettingsData | null>(null);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [excludeText, setExcludeText] = useState('');
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState<string>('');

  const load = useCallback(async () => {
    try {
      const res = await cinemaApi.getSettings();
      setForm(res.settings);
      setPreviews(res.previews);
      setExcludeText((res.settings.global_exclude_keywords || []).join(', '));
      setDirty(false);
      onDirtyChange(false);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  }, [toast, onDirtyChange]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    onDirtyChange(dirty);
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty, onDirtyChange]);

  const patch = <K extends keyof SettingsData>(key: K, val: SettingsData[K]) => {
    setForm(prev => (prev ? { ...prev, [key]: val } : prev));
    setDirty(true);
  };

  const refreshPreview = async () => {
    if (!form) return;
    try {
      const res = await cinemaApi.previewTemplates({
        tpl_movie: form.tpl_movie,
        tpl_tv: form.tpl_tv,
        tpl_anime_tv: form.tpl_anime_tv,
        tpl_anime_movie: form.tpl_anime_movie,
        tpl_anime_ova: form.tpl_anime_ova,
      });
      setPreviews(res.previews);
      toast('模板预览已刷新');
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSave = async () => {
    if (!form) return;
    setSaving(true);
    try {
      const keywords = excludeText
        .split(/[,，\n]/)
        .map(s => s.trim())
        .filter(Boolean);
      const res = await cinemaApi.saveSettings({
        ...form,
        global_exclude_keywords: keywords,
      });
      setForm(res.settings);
      setPreviews(res.previews);
      setExcludeText((res.settings.global_exclude_keywords || []).join(', '));
      setDirty(false);
      onDirtyChange(false);
      onSaved();
      toast('系统设置已保存');
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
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
        desc="集中管理下载器接入、网络代理、TMDB 与 BANGUMI 元数据、三合一路径命名模板及 NTFY 通知渠道。"
        actions={
          <Button size="sm" variant="danger" onClick={() => void handleLogoutClick()}>
            退出当前登录
          </Button>
        }
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard label="DOWNLOADER // 下载器" value={form.qb_url ? 'CONFIGURED' : 'UNSET'} sub="QBITTORRENT WEBAPI" />
        <KpiCard label="TMDB // 影视元数据" value={form.tmdb_api_key_set ? 'READY' : 'UNSET'} sub="电影与剧集发现榜单" accentGreen />
        <KpiCard label="ORGANIZE // 整理模式" value={form.organize_mode.toUpperCase()} sub="三类媒体共用统一引擎" />
        <KpiCard label="NOTIFY // 通知状态" value={form.ntfy_enabled ? 'ENABLED' : 'OFF'} sub="NTFY 精简推送" accentGreen />
      </div>

      {/* 01 // Downloader & Proxy */}
      <Panel
        idx="01"
        title="DOWNLOADER & PROXY // 下载器与网络代理"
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
              label="LOCAL DOWNLOADS // 本容器下载根目录"
              value={form.qb_save_root}
              onChange={e => patch('qb_save_root', e.target.value)}
              hint="本容器内挂载的下载目录路径，整理引擎将从此读取已完成文件。"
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
        </div>
      </Panel>

      {/* 02 // Metadata Providers */}
      <Panel
        idx="02"
        title="METADATA // TMDB 与 BANGUMI 元数据"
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
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
          <Field
            label="TMDB API KEY // 影视接口密钥"
            passwordToggle
            value={form.tmdb_api_key}
            onChange={e => patch('tmdb_api_key', e.target.value)}
            hint={form.tmdb_api_key_set ? '当前已配置密钥，留空则保持不变。支持 V3 KEY 或 V4 TOKEN。' : '用于电影与电视剧分类发现、榜单及标准元数据获取。'}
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
      </Panel>

      {/* 03 // Unified Organizer & 5 Templates */}
      <Panel
        idx="03"
        title="ORGANIZER // 三合一统一整理与命名模板"
        headRight={
          <Button size="sm" variant="topbar" onClick={() => void refreshPreview()}>
            ↻ 预览模板输出
          </Button>
        }
      >
        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            <PrefRow
              title="入库传输模式"
              desc="下载完成后从下载目录整理至媒体库的执行方式。"
              control={
                <OptionGroup
                  options={[
                    { value: 'hardlink', label: '硬链接' },
                    { value: 'move', label: '移动' },
                    { value: 'copy', label: '复制' },
                  ]}
                  value={form.organize_mode}
                  onChange={v => patch('organize_mode', v as SettingsData['organize_mode'])}
                />
              }
            />
            <PrefRow
              title="跨盘硬链自动回退复制"
              desc={
                <>
                  <div>开启：跨文件系统无法创建硬链接时自动改用复制入库。</div>
                  <div>关闭：遇到跨盘硬链失败直接报错等待人工处理。</div>
                </>
              }
              control={<Switch checked={form.organize_fallback_copy} onCheckedChange={v => patch('organize_fallback_copy', v)} />}
            />
            <PrefRow
              title="同步整理外挂字幕"
              desc={
                <>
                  <div>开启：自动匹配并重命名同集 .ASS/.SRT/.VTT/.SUP 外挂字幕。</div>
                  <div>关闭：仅整理主视频文件。</div>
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

          <div className="flex flex-col gap-3 pt-2 border-t border-[var(--border)]">
            {TEMPLATE_META.map(t => (
              <div key={t.key} className="flex flex-col gap-1">
                <Field
                  label={t.label}
                  value={String(form[t.key] || '')}
                  onChange={e => patch(t.key, e.target.value as never)}
                  hint={t.hint}
                  className="ef-mono text-[12.5px]"
                />
                {previews[t.key] && (
                  <div className="ef-mono text-[11px] text-[var(--ok)] px-2.5 py-1 bg-[var(--surface-2)] border border-[var(--border)] break-all">
                    PREVIEW: {previews[t.key]}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      </Panel>

      {/* 04 // Filter, Stalled Threshold & NTFY */}
      <Panel idx="04" title="POLICY & NTFY // 过滤策略、停更阈值与通知">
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
              onChange={e => {
                setExcludeText(e.target.value);
                setDirty(true);
              }}
              hint="多个关键词使用英文逗号分隔，命中后自动从检索结果排除。"
            />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3 pt-2 border-t border-[var(--border)]">
            <PrefRow
              title="启用 NTFY 推送通知"
              desc={
                <>
                  <div>开启：完成入库整理或触发异常时推送精简通知卡片。</div>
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

          {/* Unified Endfield Bottom Save Bar */}
          <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-3 flex-wrap">
            <span className={`ef-mono text-[11.5px] font-bold ${dirty ? 'text-[var(--warn)]' : 'text-[var(--text-3)]'}`}>
              {dirty ? 'UNSAVED CHANGES // 存在未保存的配置改动' : 'SYNCHRONIZED // 配置已同步'}
            </span>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" disabled={testing === 'ntfy'} onClick={() => void runTest('ntfy')}>
                {testing === 'ntfy' ? '发送中...' : '发送测试通知'}
              </Button>
              <Button variant="accent" disabled={saving || !dirty} onClick={() => void handleSave()}>
                {saving ? '保存中...' : '保存'}
              </Button>
            </div>
          </div>
        </div>
      </Panel>
    </section>
  );
}
