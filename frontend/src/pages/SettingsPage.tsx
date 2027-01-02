import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi } from '../api/client';
import type {
  BrowseLayout,
  CardDensity,
  DownloaderType,
  MediaServerLibrary,
  MediaServerType,
  PosterPageSize,
  SettingsData,
} from '../api/types';
import {
  Button,
  Dropdown,
  Field,
  HeroBanner,
  KpiCard,
  Modal,
  OptionGroup,
  Panel,
  PrefRow,
  Switch,
  useToast,
  type DropdownOption,
} from '../components/endfield';

interface SettingsPageProps {
  onSaved: () => void;
  onDisplayChanged?: (browseLayout: BrowseLayout, pageSize: PosterPageSize, cardDensity: CardDensity) => void;
  onDirtyChange: (dirty: boolean) => void;
}

type SectionKey = 'downloader' | 'proxy' | 'metadata' | 'policy' | 'organizer' | 'media_server' | 'ntfy';
type TemplateKey = 'tpl_unified' | 'tpl_movie' | 'tpl_tv' | 'tpl_anime_tv' | 'tpl_ova';
type SecretSettingKey = 'qb_password' | 'tmdb_api_key' | 'bgm_token' | 'media_server_api_key' | 'ntfy_token';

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

const NOTIFY_CHANNEL_OPTIONS: Array<{ value: 'ntfy' | 'email'; label: string }> = [
  { value: 'ntfy', label: 'NTFY 推送' },
  { value: 'email', label: '邮件转发' },
];

const MAIL_SECURITY_OPTIONS: Array<{ value: 'none' | 'starttls' | 'ssl'; label: string }> = [
  { value: 'none', label: '无加密（内网中继）' },
  { value: 'starttls', label: 'STARTTLS' },
  { value: 'ssl', label: 'SSL/TLS' },
];

const BD_SPECIAL_OPTIONS: Array<{ value: 'season00' | 'ignore'; label: string }> = [
  { value: 'season00', label: '归入 Season 00' },
  { value: 'ignore', label: '忽略并清理' },
];

const BD_EXTRA_OPTIONS: Array<{ value: 'ignore' | 'extras'; label: string }> = [
  { value: 'ignore', label: '忽略并清理' },
  { value: 'extras', label: '归入 extras/ 目录' },
];

const BD_THEME_MUSIC_OPTIONS: Array<{ value: 'ignore' | 'theme_music'; label: string }> = [
  { value: 'ignore', label: '忽略并清理' },
  { value: 'theme_music', label: '提取至 theme-music/' },
];

const SECRET_KEEP_SENTINEL = '__KEEP__';

function normalizeSettings(raw: SettingsData): SettingsData {
  return {
    ...raw,
    auto_delete_organized_task: raw.auto_delete_organized_task ?? false,
    qb_tag_movie: raw.qb_tag_movie ?? 'cmhub-ch-movie',
    qb_tag_tv: raw.qb_tag_tv ?? 'cmhub-ch-tv',
    qb_tag_anime: raw.qb_tag_anime ?? 'cmhub-ch-anime',
    bd_special_policy: raw.bd_special_policy ?? 'season00',
    bd_extra_policy: raw.bd_extra_policy ?? 'ignore',
    bd_theme_music_policy: raw.bd_theme_music_policy ?? 'ignore',
    notify_channel: raw.notify_channel ?? 'ntfy',
    mail_to: raw.mail_to ?? '',
    mail_relay_host: raw.mail_relay_host ?? '',
    mail_from: raw.mail_from ?? '',
    mail_security: raw.mail_security ?? 'none',
    mail_username: raw.mail_username ?? '',
    mail_password: raw.mail_password || (raw.mail_has_password ? SECRET_KEEP_SENTINEL : ''),
    mail_subject_prefix: raw.mail_subject_prefix ?? '',
    mail_relay_env_configured: Boolean(raw.mail_relay_env_configured),
    mail_from_env_configured: Boolean(raw.mail_from_env_configured),
    mail_has_password: Boolean(raw.mail_has_password),
  };
}

const ALL_TPL_SCOPES: TemplateKey[] = ['tpl_unified', 'tpl_movie', 'tpl_tv', 'tpl_anime_tv', 'tpl_ova'];
const EP_TPL_SCOPES: TemplateKey[] = ['tpl_unified', 'tpl_tv', 'tpl_anime_tv', 'tpl_ova'];

const TEMPLATE_VARIABLES: Array<{
  token: string;
  label: string;
  desc: string;
  sample: string;
  scopes: TemplateKey[];
}> = [
  { token: '{year}', label: '发行年份', desc: '4 位发行或首播年份', sample: '2023', scopes: ALL_TPL_SCOPES },
  { token: '{title}', label: '中文标题', desc: 'TMDB / BANGUMI 中文片名', sample: '葬送的芙莉莲', scopes: ALL_TPL_SCOPES },
  { token: '{original_title}', label: '原始片名', desc: '作品原语言官方标题（日/英/中）', sample: '葬送のフリーレン', scopes: ALL_TPL_SCOPES },
  { token: '{season_episode}', label: '标准季集号', desc: '剧集/动画输出 S01E12，电影自动省略', sample: 'S01E12', scopes: EP_TPL_SCOPES },
  { token: '{season:02d}', label: '两位季号', desc: '补零两位季号', sample: '01', scopes: EP_TPL_SCOPES },
  { token: '{episode:02d}', label: '两位集号', desc: '补零两位集号', sample: '12', scopes: EP_TPL_SCOPES },
  { token: '{season}', label: '季号数字', desc: '不补零季号整数', sample: '1', scopes: EP_TPL_SCOPES },
  { token: '{episode}', label: '集号数字', desc: '不补零集号整数', sample: '12', scopes: EP_TPL_SCOPES },
  { token: '{resolution}', label: '视频分辨率', desc: '自动识别清晰度标识', sample: '2160P / 1080P', scopes: ALL_TPL_SCOPES },
  { token: '{codec}', label: '视频编码', desc: '自动识别编码格式', sample: 'HEVC / AV1 / H264', scopes: ALL_TPL_SCOPES },
  { token: '{subgroup}', label: '字幕组 / 发布组', desc: '来源字幕组或压制组名称', sample: 'ANi / LoliHouse', scopes: ALL_TPL_SCOPES },
  { token: '{tmdb_id}', label: 'TMDB ID', desc: 'TMDB 媒体条目数字编号', sample: '157336', scopes: ALL_TPL_SCOPES },
  { token: '{bgm_id}', label: 'BANGUMI ID', desc: 'BANGUMI 番剧条目数字编号', sample: '400602', scopes: ALL_TPL_SCOPES },
];

const TEMPLATE_TITLE_MAP: Record<TemplateKey, string> = {
  tpl_unified: '通用命名模板',
  tpl_movie: '电影命名模板',
  tpl_tv: '剧集命名模板',
  tpl_anime_tv: '动画 TV 模板',
  tpl_ova: '动画 OVA 模板',
};

export function SettingsPage({ onSaved, onDisplayChanged, onDirtyChange }: SettingsPageProps) {
  const { toast } = useToast();

  const [form, setForm] = useState<SettingsData | null>(null);
  const [saved, setSaved] = useState<SettingsData | null>(null);
  const [loadError, setLoadError] = useState('');
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [excludeText, setExcludeText] = useState('');
  const [savedExcludeText, setSavedExcludeText] = useState('');
  const [savingSection, setSavingSection] = useState<SectionKey | ''>('');
  const [testing, setTesting] = useState<string>('');
  const [libraries, setLibraries] = useState<MediaServerLibrary[]>([]);
  const [libsLoading, setLibsLoading] = useState(false);
  const [libsError, setLibsError] = useState('');
  const autoFetchedLibsRef = useRef(false);

  const [varPickerTarget, setVarPickerTarget] = useState<TemplateKey | null>(null);
  const [showAdvancedSmtp, setShowAdvancedSmtp] = useState(false);
  const [isXl, setIsXl] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.matchMedia('(min-width: 1280px)').matches : true,
  );
  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1280px)');
    const onChange = (e: MediaQueryListEvent) => setIsXl(e.matches);
    setIsXl(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  const load = useCallback(async () => {
    setLoadError('');
    try {
      const res = await cinemaApi.getSettings();
      const kwStr = (res.settings.global_exclude_keywords || []).join(', ');
      const settings = normalizeSettings(res.settings);
      setForm(settings);
      setSaved(settings);
      setPreviews(res.previews);
      setExcludeText(kwStr);
      setSavedExcludeText(kwStr);
      setLoadError('');
      onDirtyChange(false);
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setLoadError(message);
      toast(message);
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
      form.qb_tag_movie !== saved.qb_tag_movie ||
      form.qb_tag_tv !== saved.qb_tag_tv ||
      form.qb_tag_anime !== saved.qb_tag_anime ||
      form.qb_username !== saved.qb_username ||
      form.qb_password !== saved.qb_password ||
      form.qb_save_root !== saved.qb_save_root ||
      form.qb_remote_root !== saved.qb_remote_root ||
      Boolean(form.qb_auto_delete_completed) !== Boolean(saved.qb_auto_delete_completed) ||
      Boolean(form.auto_delete_organized_task ?? false) !==
        Boolean(saved.auto_delete_organized_task ?? false)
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
    return form.tmdb_api_key !== saved.tmdb_api_key || form.bgm_token !== saved.bgm_token;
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
      form.split_naming_templates !== saved.split_naming_templates ||
      (form.bd_special_policy || 'season00') !== (saved.bd_special_policy || 'season00') ||
      (form.bd_extra_policy || 'ignore') !== (saved.bd_extra_policy || 'ignore') ||
      (form.bd_theme_music_policy || 'ignore') !== (saved.bd_theme_music_policy || 'ignore') ||
      form.dir_movie !== saved.dir_movie ||
      form.dir_tv !== saved.dir_tv ||
      form.dir_anime !== saved.dir_anime ||
      form.tpl_unified !== saved.tpl_unified ||
      form.tpl_movie !== saved.tpl_movie ||
      form.tpl_tv !== saved.tpl_tv ||
      form.tpl_anime_tv !== saved.tpl_anime_tv ||
      form.tpl_ova !== saved.tpl_ova
    );
  }, [form, saved]);

  const dirtyMediaServer = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.media_server_type !== saved.media_server_type ||
      form.media_server_url !== saved.media_server_url ||
      form.media_server_api_key !== saved.media_server_api_key ||
      Boolean(form.inventory_monitor_enabled ?? true) !== Boolean(saved.inventory_monitor_enabled ?? true) ||
      (form.emby_lib_movie || '') !== (saved.emby_lib_movie || '') ||
      (form.emby_lib_tv || '') !== (saved.emby_lib_tv || '') ||
      (form.emby_lib_anime || '') !== (saved.emby_lib_anime || '')
    );
  }, [form, saved]);

  const dirtyNtfy = useMemo(() => {
    if (!form || !saved) return false;
    return (
      form.ntfy_enabled !== saved.ntfy_enabled ||
      (form.notify_channel || 'ntfy') !== (saved.notify_channel || 'ntfy') ||
      form.ntfy_host !== saved.ntfy_host ||
      form.ntfy_base !== saved.ntfy_base ||
      form.ntfy_topic !== saved.ntfy_topic ||
      form.ntfy_token !== saved.ntfy_token ||
      (form.mail_to || '') !== (saved.mail_to || '') ||
      (form.mail_relay_host || '') !== (saved.mail_relay_host || '') ||
      (form.mail_from || '') !== (saved.mail_from || '') ||
      (form.mail_security || 'none') !== (saved.mail_security || 'none') ||
      (form.mail_username || '') !== (saved.mail_username || '') ||
      (form.mail_password || '') !== (saved.mail_password || '') ||
      (form.mail_subject_prefix || '') !== (saved.mail_subject_prefix || '')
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

  const secretSavePatch = useCallback(
    (key: SecretSettingKey, trim = false): Record<string, unknown> => {
      if (!form || !saved) return {};
      const current = trim ? String(form[key] || '').trim() : String(form[key] || '');
      const previous = trim ? String(saved[key] || '').trim() : String(saved[key] || '');
      if (current === previous) return {};
      if (!current && previous) return { [key]: '', [`clear_${key}`]: true };
      if (!current) return {};
      return { [key]: current };
    },
    [form, saved],
  );

  const buildMediaServerDraft = useCallback(() => {
    if (!form) return {};
    return {
      media_server_type: form.media_server_type || 'emby',
      media_server_url: (form.media_server_url || '').trim(),
      ...secretSavePatch('media_server_api_key', true),
    };
  }, [form, secretSavePatch]);

  const fetchLibraries = useCallback(
    async (manual = false) => {
      if (!form) return;
      setLibsLoading(true);
      setLibsError('');
      try {
        const res = await cinemaApi.listMediaServerLibraries(buildMediaServerDraft());
        setLibraries(res.libraries || []);
        if (!res.ok) {
          const msg = res.message || '拉取媒体库失败';
          setLibsError(msg);
          if (manual) toast(msg);
        } else if (manual) {
          toast(`已拉取 ${res.libraries.length} 个媒体库`);
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setLibsError(msg);
        if (manual) toast(msg);
      } finally {
        setLibsLoading(false);
      }
    },
    [form, buildMediaServerDraft, toast],
  );

  useEffect(() => {
    if (!form || !saved || autoFetchedLibsRef.current) return;
    const matchesSaved =
      form.media_server_type === saved.media_server_type &&
      (form.media_server_url || '').trim() === (saved.media_server_url || '').trim() &&
      form.media_server_api_key === saved.media_server_api_key;
    if (matchesSaved && (saved.media_server_url || '').trim() && saved.media_server_api_key_set) {
      autoFetchedLibsRef.current = true;
      void fetchLibraries(false);
    }
  }, [form, saved, fetchLibraries]);

  const handleUpdateDisplay = async (
    next: Partial<Pick<SettingsData, 'browse_layout' | 'card_density' | 'page_size'>>,
  ) => {
    if (!form) return;
    const nextLayout: BrowseLayout = next.browse_layout || form.browse_layout || 'pagination';
    const nextDensity: CardDensity = next.card_density || form.card_density || 'standard';
    const nextSize: PosterPageSize = next.page_size || form.page_size || 30;
    try {
      const res = await cinemaApi.saveSettings({
        browse_layout: nextLayout,
        card_density: nextDensity,
        page_size: nextSize,
      });
      const savedLayout = res.settings.browse_layout;
      const savedDensity = res.settings.card_density;
      const savedSize = res.settings.page_size;
      setForm(prev =>
        prev
          ? { ...prev, browse_layout: savedLayout, card_density: savedDensity, page_size: savedSize }
          : prev,
      );
      setSaved(prev =>
        prev
          ? {
              ...prev,
              browse_layout: savedLayout,
              card_density: savedDensity,
              page_size: savedSize,
            }
          : res.settings,
      );
      onDisplayChanged?.(savedLayout, savedSize, savedDensity);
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
    const inputEl = document.getElementById(`tpl-input-${key}`) as HTMLInputElement | null;
    let nextVal = current + token;
    if (inputEl && typeof inputEl.selectionStart === 'number' && typeof inputEl.selectionEnd === 'number') {
      const start = inputEl.selectionStart;
      const end = inputEl.selectionEnd;
      nextVal = current.slice(0, start) + token + current.slice(end);
    }
    patch(key, nextVal as never);
    toast(`已插入变量 ${token} 至${TEMPLATE_TITLE_MAP[key]}`);
  };

  const refreshPreview = async (override?: Partial<SettingsData>, silent = false) => {
    if (!form) return;
    const src = { ...form, ...(override || {}) };
    try {
      const res = await cinemaApi.previewTemplates({
        split_naming_templates: Boolean(src.split_naming_templates),
        dir_movie: src.dir_movie,
        dir_tv: src.dir_tv,
        dir_anime: src.dir_anime,
        tpl_unified: src.tpl_unified,
        tpl_movie: src.tpl_movie,
        tpl_tv: src.tpl_tv,
        tpl_anime_tv: src.tpl_anime_tv,
        tpl_ova: src.tpl_ova,
      });
      setPreviews(res.previews);
      if (!silent) toast('模板预览已刷新');
    } catch (e) {
      if (!silent) toast(e instanceof Error ? e.message : String(e));
    }
  };

  const saveSection = async (
    section: SectionKey,
    payload: Partial<SettingsData> & Record<string, unknown>,
    okMsg: string,
  ) => {
    setSavingSection(section);
    try {
      const res = await cinemaApi.saveSettings(payload);
      const nextSaved = normalizeSettings(res.settings);
      const nextKwStr = (nextSaved.global_exclude_keywords || []).join(', ');
      setSaved(nextSaved);
      setPreviews(res.previews);
      setForm(prev => {
        if (!prev) return nextSaved;
        const merged = { ...prev };
        for (const k of Object.keys(payload)) {
          if (k in nextSaved) {
            const sk = k as keyof SettingsData;
            merged[sk] = nextSaved[sk] as never;
          }
        }
        merged.qb_password_set = nextSaved.qb_password_set;
        merged.tmdb_api_key_set = nextSaved.tmdb_api_key_set;
        merged.bgm_token_set = nextSaved.bgm_token_set;
        merged.media_server_api_key_set = nextSaved.media_server_api_key_set;
        merged.ntfy_token_set = nextSaved.ntfy_token_set;
        merged.mail_has_password = nextSaved.mail_has_password;
        merged.mail_relay_env_configured = nextSaved.mail_relay_env_configured;
        merged.mail_from_env_configured = nextSaved.mail_from_env_configured;
        if ('mail_password' in payload || 'clear_mail_password' in payload) {
          merged.mail_password = nextSaved.mail_password;
        }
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
      const res =
        kind === 'qb'
          ? await cinemaApi.testQb()
          : kind === 'tmdb'
            ? await cinemaApi.testTmdb()
            : kind === 'bgm'
              ? await cinemaApi.testBgm()
              : kind === 'media_server'
                ? await cinemaApi.testMediaServer(buildMediaServerDraft())
                : await cinemaApi.testNtfy(
                    form
                      ? (form.notify_channel || 'ntfy') === 'email'
                        ? {
                            notify_channel: 'email',
                            mail_to: (form.mail_to || '').trim(),
                            mail_relay_host: (form.mail_relay_host || '').trim(),
                            mail_from: (form.mail_from || '').trim(),
                            mail_security: form.mail_security || 'none',
                            mail_username: (form.mail_username || '').trim(),
                            mail_subject_prefix: (form.mail_subject_prefix || '').trim(),
                            ...(form.mail_password === SECRET_KEEP_SENTINEL
                              ? { mail_password: SECRET_KEEP_SENTINEL }
                              : form.mail_password
                                ? { mail_password: form.mail_password }
                                : saved?.mail_has_password
                                  ? { mail_password: '', clear_mail_password: true }
                                  : {}),
                          }
                        : {
                            notify_channel: 'ntfy',
                            ntfy_host: form.ntfy_host.trim(),
                            ntfy_base: form.ntfy_base.trim(),
                            ntfy_topic: form.ntfy_topic.trim(),
                            ...secretSavePatch('ntfy_token', true),
                          }
                      : undefined,
                  );
      toast(res.message);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setTesting('');
    }
  };

  if (!form || !saved) {
    if (loadError) {
      return (
        <section key="settings-error" className="ef-anim-page w-full py-12 px-4 text-center flex flex-col items-center gap-3">
          <div className="text-[14px] font-extrabold text-[var(--danger)]">系统设置加载失败</div>
          <p className="m-0 max-w-[520px] text-[12.5px] text-[var(--text-2)] break-all">{loadError}</p>
          <Button size="sm" variant="outline" onClick={() => void load()}>
            ↻ 重试
          </Button>
        </section>
      );
    }
    return (
      <section key="settings-loading" className="ef-anim-page w-full py-16 text-center ef-mono text-[12px] text-[var(--text-3)] ef-anim-pulse">
        正在加载系统设置...
      </section>
    );
  }

  const dlType = form.downloader_type || 'qbittorrent';
  const dlLabel = DOWNLOADER_OPTIONS.find(d => d.value === dlType)?.label || 'QBITTORRENT';
  const msType = form.media_server_type || 'emby';
  const densityLabel = (form.card_density || 'standard').toUpperCase();

  const templateItems = form.split_naming_templates
    ? [
        {
          key: 'tpl_movie' as TemplateKey,
          title: '电影命名模板',
          defaultTpl: '{year}-{original_title}',
          hint: '电影与动画剧场版使用此命名模板。',
          previewRows: [
            previews.movie ? `电影: ${previews.movie}` : '',
            previews.anime_movie ? `剧场版: ${previews.anime_movie}` : '',
          ].filter(Boolean),
        },
        {
          key: 'tpl_tv' as TemplateKey,
          title: '剧集命名模板',
          defaultTpl: '{year}-{original_title}/S{season:02d}E{episode:02d}',
          hint: '电视剧归档重命名模板。',
          previewRows: previews.tv ? [`剧集: ${previews.tv}`] : [],
        },
        {
          key: 'tpl_anime_tv' as TemplateKey,
          title: '动画 TV 模板',
          defaultTpl: '{year}-{original_title}/S{season:02d}E{episode:02d}',
          hint: '动画 TV 番剧归档重命名模板。',
          previewRows: previews.anime_tv ? [`动画 TV: ${previews.anime_tv}`] : [],
        },
        {
          key: 'tpl_ova' as TemplateKey,
          title: '动画 OVA 模板',
          defaultTpl: '{year}-{original_title}/S00E{episode:02d}',
          hint: '动画 OVA / OAD / 特别篇归档重命名模板。',
          previewRows: previews.anime_ova ? [`动画 OVA: ${previews.anime_ova}`] : [],
        },
      ]
    : [
        {
          key: 'tpl_unified' as TemplateKey,
          title: '通用命名模板',
          defaultTpl: '{year}-{original_title}/{season_episode}',
          hint: '电影自动省略季集号，剧集与动画自动补全 SxxExx。',
          previewRows: [
            previews.movie ? `电影: ${previews.movie}` : '',
            previews.tv ? `剧集: ${previews.tv}` : '',
            previews.anime_tv ? `动画 TV: ${previews.anime_tv}` : '',
            previews.anime_ova ? `动画 OVA: ${previews.anime_ova}` : '',
          ].filter(Boolean),
        },
      ];

  const libraryOptionsFor = (key: 'emby_lib_movie' | 'emby_lib_tv' | 'emby_lib_anime'): DropdownOption[] => {
    const current = String(form[key] || '').trim();
    const opts: DropdownOption[] = [{ value: '', label: '未绑定媒体库' }];
    for (const lib of libraries) {
      const libId = String(lib.id || '').trim();
      if (!libId) continue;
      const typeLabel = String(lib.collection_type || '').trim().toUpperCase() || 'LIBRARY';
      opts.push({
        value: libId,
        label: lib.name || libId,
        sub: `${typeLabel} · ${libId}`,
      });
    }
    if (current && !opts.some(o => o.value === current)) {
      opts.push({ value: current, label: `已绑定媒体库 ${current}` });
    }
    return opts;
  };

  return (
    <section key="settings-loaded" className="ef-anim-page w-full flex flex-col gap-4">
      <HeroBanner
        kicker="CHANNEL 05 // SETTINGS"
        title="SETTINGS // 系统设置"
        desc="分板块管理界面显示、下载器接入、网络代理、元数据接口、停更过滤策略、命名模板、媒体服务器与 NTFY 通知。"
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard label="DOWNLOADER // 下载器" value={dlLabel} sub={form.qb_url ? '已配置服务地址' : '尚未配置地址'} tone={form.qb_url ? 'ok' : 'default'} />
        <KpiCard
          label="MEDIA SERVER // 媒体库"
          value={form.media_server_url && form.media_server_api_key_set ? msType.toUpperCase() : 'UNSET'}
          sub="EMBY / JELLYFIN 库内核查"
          tone={form.media_server_url && form.media_server_api_key_set ? 'ok' : 'default'}
        />
        <KpiCard label="PROXY // 网络代理" value={form.proxy_enabled ? 'ENABLED' : 'DIRECT'} sub="外网索引与元数据路由" tone={form.proxy_enabled ? 'ok' : 'default'} />
        <KpiCard
          label="NOTIFY // 推送通知"
          value={form.ntfy_enabled ? 'ENABLED' : 'OFF'}
          sub={(form.notify_channel || 'ntfy') === 'email' ? 'EMAIL 邮件转发' : 'NTFY 内网优先自动回退'}
          tone={form.ntfy_enabled ? 'ok' : 'default'}
        />
      </div>

      {/* True left-to-right shortest-column 2-col layout on fullscreen, sequential 01..08 on half-screen */}
      {(() => {
        const panelDisplay = (
        <Panel
          className="cm-panel"
          idx="01"
          title="DISPLAY // 界面显示设置"
          tag={`${form.browse_layout === 'waterfall' ? 'WATERFALL' : `${form.page_size || 30}/PAGE`} · ${densityLabel}`}
          tagTone="ok"
        >
          <div className="flex flex-col gap-3">
            <PrefRow
              title="浏览布局模式"
              desc="选择列表的翻页或瀑布流自动追加方式。"
              control={
                <OptionGroup
                  value={form.browse_layout || 'pagination'}
                  onChange={v => void handleUpdateDisplay({ browse_layout: v as BrowseLayout })}
                  options={[
                    { value: 'pagination', label: '分页模式' },
                    { value: 'waterfall', label: '瀑布流' },
                  ]}
                />
              }
            />
            <PrefRow
              title="卡片显示密度"
              desc="调整频道与订阅列表单行展示的封面尺寸与列数。"
              control={
                <OptionGroup
                  value={(form.card_density || 'standard') as CardDensity}
                  onChange={v => void handleUpdateDisplay({ card_density: v as CardDensity })}
                  options={[
                    { value: 'comfortable', label: '舒适' },
                    { value: 'standard', label: '标准' },
                    { value: 'compact', label: '紧凑' },
                  ]}
                />
              }
            />
            <PrefRow
              title="每页加载数量"
              desc="控制分页模式的单页数量或瀑布流的单次追加数量。"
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
        );

        const panelDownloader = (
        <Panel
          className="cm-panel"
          idx="02"
          title="DOWNLOADER // 下载终端设置"
          tag={dirtyDownloader ? 'UNSAVED' : form.qb_url ? 'READY' : 'UNSET'}
          tagTone={dirtyDownloader ? 'warn' : form.qb_url ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">下载器类型</span>
              <OptionGroup
                options={DOWNLOADER_OPTIONS}
                value={dlType}
                onChange={v => patch('downloader_type', v as DownloaderType)}
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field
                label="下载服务地址"
                value={form.qb_url}
                onChange={e => patch('qb_url', e.target.value)}
                hint="填写本容器可直接访问的下载器接口地址。"
              />

              {(dlType === 'qbittorrent' || dlType === 'transmission') && (
                <Field
                  label={dlType === 'transmission' ? '统一下载标签' : '统一下载分类'}
                  optional
                  value={form.qb_category}
                  onChange={e => patch('qb_category', e.target.value)}
                  hint="推送至下载器的任务统一附带该标识。"
                />
              )}

              {(dlType === 'qbittorrent' || dlType === 'transmission') && (
                <Field
                  label="登录账号"
                  value={form.qb_username}
                  onChange={e => patch('qb_username', e.target.value)}
                />
              )}

              <Field
                label={dlType === 'aria2' ? '访问鉴权密钥' : '登录密码'}
                passwordToggle
                value={form.qb_password}
                onChange={e => patch('qb_password', e.target.value)}
                hint="已保存凭据以圆点遮蔽，点击显示按钮可核对。"
              />

              <Field
                label="本地下载目录"
                value={form.qb_save_root}
                onChange={e => patch('qb_save_root', e.target.value)}
                hint="填写本容器读取已完成文件的根目录。"
              />
              <Field
                label="远端映射目录"
                optional
                value={form.qb_remote_root}
                onChange={e => patch('qb_remote_root', e.target.value)}
                hint="下载器中的路径，与本容器挂载路径一致时填写相同值。"
              />
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <Field
                label="电影频道标签"
                value={form.qb_tag_movie ?? ''}
                onChange={e => patch('qb_tag_movie', e.target.value)}
              />
              <Field
                label="剧集频道标签"
                value={form.qb_tag_tv ?? ''}
                onChange={e => patch('qb_tag_tv', e.target.value)}
              />
              <Field
                label="动画频道标签"
                value={form.qb_tag_anime ?? ''}
                onChange={e => patch('qb_tag_anime', e.target.value)}
              />
            </div>

            <PrefRow
              title="入库清理任务"
              desc={
                <>
                  <div>开启后入库完成自动移动文件并删除下载器任务；</div>
                  <div>关闭则硬链/复制入库并保留源文件与下载器任务以便做种。</div>
                </>
              }
              control={
                <Switch
                  checked={form.qb_auto_delete_completed ?? true}
                  onCheckedChange={v => patch('qb_auto_delete_completed', v)}
                />
              }
            />

            <PrefRow
              title="入库清理记录"
              desc={
                <>
                  <div>开启后入库完成自动删除本页下载记录；</div>
                  <div>关闭则保留历史记录便于核对。</div>
                </>
              }
              control={
                <Switch
                  checked={form.auto_delete_organized_task ?? false}
                  onCheckedChange={v => patch('auto_delete_organized_task', v)}
                />
              }
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              {dirtyDownloader ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <div className="flex items-center gap-2 flex-wrap">
                <Button size="md" variant="outline" disabled={testing === 'qb'} onClick={() => void runTest('qb')}>
                  {testing === 'qb' ? '检测中...' : '▶ 测试连接'}
                </Button>
                <Button
                  size="md"
                  variant="accent"
                  disabled={savingSection === 'downloader' || !dirtyDownloader}
                  onClick={() =>
                    void saveSection(
                      'downloader',
                      {
                        downloader_type: form.downloader_type,
                        qb_url: form.qb_url,
                        qb_category: form.qb_category,
                        qb_tag_movie: form.qb_tag_movie ?? '',
                        qb_tag_tv: form.qb_tag_tv ?? '',
                        qb_tag_anime: form.qb_tag_anime ?? '',
                        qb_username: form.qb_username,
                        ...secretSavePatch('qb_password'),
                        qb_save_root: form.qb_save_root,
                        qb_remote_root: form.qb_remote_root,
                        qb_auto_delete_completed: form.qb_auto_delete_completed ?? true,
                        auto_delete_organized_task: form.auto_delete_organized_task ?? false,
                      },
                      '下载器配置已保存',
                    )
                  }
                >
                  {savingSection === 'downloader' ? '保存中...' : 'APPLY // 保存'}
                </Button>
              </div>
            </div>
          </div>
        </Panel>
        );

        const panelProxy = (
        <Panel
          className="cm-panel"
          idx="06"
          title="PROXY // 网络代理设置"
          tag={dirtyProxy ? 'UNSAVED' : form.proxy_enabled ? 'ENABLED' : 'DIRECT'}
          tagTone={dirtyProxy ? 'warn' : form.proxy_enabled ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <PrefRow
              title="启用网络代理"
              desc={
                <>
                  <div>开启：外网索引与元数据接口按需经下方代理出口访问。</div>
                  <div>关闭：全部外网请求走容器直连网络。</div>
                </>
              }
              control={<Switch checked={form.proxy_enabled} onCheckedChange={v => patch('proxy_enabled', v)} />}
            />

            <Field
              label="代理服务地址"
              value={form.proxy_url}
              onChange={e => patch('proxy_url', e.target.value)}
              hint="支持 HTTP / HTTPS / SOCKS5 / SOCKS5H 代理协议，请填写完整服务地址与端口。"
            />

            <PrefRow
              title="影视接口代理"
              desc={
                <>
                  <div>开启：TMDB 元数据与海报经代理拉取。</div>
                  <div>关闭：TMDB 元数据与海报直接从源站拉取。</div>
                </>
              }
              control={<Switch checked={form.tmdb_use_proxy} onCheckedChange={v => patch('tmdb_use_proxy', v)} />}
            />

            <PrefRow
              title="番剧接口代理"
              desc={
                <>
                  <div>开启：BANGUMI 接口与封面经代理拉取。</div>
                  <div>关闭：BANGUMI 接口与封面直接从源站拉取。</div>
                </>
              }
              control={<Switch checked={form.bgm_use_proxy} onCheckedChange={v => patch('bgm_use_proxy', v)} />}
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              {dirtyProxy ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <Button
                size="md"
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
                {savingSection === 'proxy' ? '保存中...' : 'APPLY // 保存'}
              </Button>
            </div>
          </div>
        </Panel>
        );

        const panelMetadata = (
        <Panel
          className="cm-panel"
          idx="03"
          title="METADATA // 元数据接口"
          tag={dirtyMetadata ? 'UNSAVED' : form.tmdb_api_key || form.tmdb_api_key_set ? 'READY' : 'UNSET'}
          tagTone={dirtyMetadata ? 'warn' : form.tmdb_api_key || form.tmdb_api_key_set ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <Field
              label="影视接口密钥"
              passwordToggle
              value={form.tmdb_api_key}
              onChange={e => patch('tmdb_api_key', e.target.value)}
              hint="用于电影、剧集榜单与官方海报拉取，兼容 V3 KEY 与 V4 TOKEN。"
            />
            <Field
              label="番剧访问令牌"
              optional
              passwordToggle
              value={form.bgm_token}
              onChange={e => patch('bgm_token', e.target.value)}
              hint="留空时匿名访问公开榜单与放送表。"
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              {dirtyMetadata ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <div className="flex items-center gap-2 flex-wrap">
                <Button size="md" variant="outline" disabled={testing === 'tmdb'} onClick={() => void runTest('tmdb')}>
                  {testing === 'tmdb' ? '检测中...' : '▶ 测试 TMDB'}
                </Button>
                <Button size="md" variant="outline" disabled={testing === 'bgm'} onClick={() => void runTest('bgm')}>
                  {testing === 'bgm' ? '检测中...' : '▶ 测试 BANGUMI'}
                </Button>
                <Button
                  size="md"
                  variant="accent"
                  disabled={savingSection === 'metadata' || !dirtyMetadata}
                  onClick={() =>
                    void saveSection(
                      'metadata',
                      {
                        ...secretSavePatch('tmdb_api_key'),
                        ...secretSavePatch('bgm_token'),
                      },
                      '元数据配置已保存',
                    )
                  }
                >
                  {savingSection === 'metadata' ? '保存中...' : 'APPLY // 保存'}
                </Button>
              </div>
            </div>
          </div>
        </Panel>
        );

        const panelPolicy = (
        <Panel
          className="cm-panel"
          idx="04"
          title="POLICY // 停更过滤策略"
          tag={dirtyPolicy ? 'UNSAVED' : `STALLED ${form.stalled_days}D`}
          tagTone={dirtyPolicy ? 'warn' : 'ok'}
        >
          <div className="flex flex-col gap-3">
            <Field
              label="停更判定天数"
              type="number"
              min={3}
              max={90}
              value={form.stalled_days}
              onChange={e => patch('stalled_days', Math.max(3, Number(e.target.value) || 14))}
              hint="连载作品超出该天数未检出新集时标记为已停更。"
            />
            <Field
              label="全局排除词"
              optional
              value={excludeText}
              onChange={e => setExcludeText(e.target.value)}
              hint="多个词条以英文逗号分隔，命中项自动移出检索结果。"
            />

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              {dirtyPolicy ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <Button
                size="md"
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
                {savingSection === 'policy' ? '保存中...' : 'APPLY // 保存'}
              </Button>
            </div>
          </div>
        </Panel>
        );

        const panelTemplates = (
        <Panel
          className="cm-panel"
          idx="05"
          title="TEMPLATES // 目录命名模板"
          tag={dirtyOrganizer ? 'UNSAVED' : form.split_naming_templates ? 'SPLIT' : 'UNIFIED'}
          tagTone={dirtyOrganizer ? 'warn' : 'ok'}
        >
          <div className="flex flex-col gap-3">
            <PrefRow
              title="同步迁移字幕"
              desc={
                <>
                  <div>开启：自动匹配并重命名同集外挂字幕文件同步迁移。</div>
                  <div>关闭：仅迁移视频文件，不处理外挂字幕。</div>
                </>
              }
              control={<Switch checked={form.organize_keep_subtitles} onCheckedChange={v => patch('organize_keep_subtitles', v)} />}
            />
            <PrefRow
              title="覆盖同名文件"
              desc={
                <>
                  <div>开启：目标路径已存在同名文件时执行覆盖替换。</div>
                  <div>关闭：目标路径已存在同名文件时跳过并保留原文件。</div>
                </>
              }
              control={<Switch checked={form.organize_overwrite} onCheckedChange={v => patch('organize_overwrite', v)} />}
            />
            <PrefRow
              title="独立影视模板"
              desc={
                <>
                  <div>开启：分别定制电影、剧集、动画 TV 与动画 OVA 命名规则。</div>
                  <div>关闭：收敛为单条通用命名模板统一应用于所有入库作品。</div>
                </>
              }
              control={
                <Switch
                  checked={Boolean(form.split_naming_templates)}
                  onCheckedChange={v => {
                    patch('split_naming_templates', v);
                    void refreshPreview({ split_naming_templates: v }, true);
                  }}
                />
              }
            />

            <div className="flex flex-col gap-3 pt-2 border-t border-[var(--border)]">
              <span className="text-[12.5px] font-bold text-[var(--text)]">BD 原盘特典策略矩阵</span>
              <PrefRow
                title="动画特别篇（OVA / OAD / SP）"
                desc="控制蓝光原盘或合集内附带特别篇视频的入库归档方式。"
                control={
                  <OptionGroup
                    options={BD_SPECIAL_OPTIONS}
                    value={form.bd_special_policy || 'season00'}
                    onChange={v => patch('bd_special_policy', v)}
                  />
                }
              />
              <PrefRow
                title="映像特典（OP / ED / PV / Menu）"
                desc="控制无正片编号的特典短片与菜单映像的处理策略。"
                control={
                  <OptionGroup
                    options={BD_EXTRA_OPTIONS}
                    value={form.bd_extra_policy || 'ignore'}
                    onChange={v => patch('bd_extra_policy', v)}
                  />
                }
              />
              <PrefRow
                title="附带主题曲音频（CDs / OST）"
                desc="控制原盘附带音轨与 OST 音频文件的整理方式。"
                control={
                  <OptionGroup
                    options={BD_THEME_MUSIC_OPTIONS}
                    value={form.bd_theme_music_policy || 'ignore'}
                    onChange={v => patch('bd_theme_music_policy', v)}
                  />
                }
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-2 border-t border-[var(--border)]">
              <Field
                label="电影归档目录"
                value={form.dir_movie}
                onChange={e => patch('dir_movie', e.target.value)}
                className="ef-mono text-[12.5px]"
                hint="电影与剧场版根目录。"
              />
              <Field
                label="剧集归档目录"
                value={form.dir_tv}
                onChange={e => patch('dir_tv', e.target.value)}
                className="ef-mono text-[12.5px]"
                hint="电视剧迁移根目录。"
              />
              <Field
                label="动画归档目录"
                value={form.dir_anime}
                onChange={e => patch('dir_anime', e.target.value)}
                className="ef-mono text-[12.5px]"
                hint="动画 TV 与 OVA 目录。"
              />
            </div>

            <div className="flex flex-col gap-3 pt-2 border-t border-[var(--border)]">
              {templateItems.map(item => (
                <div key={item.key} className="flex flex-col gap-1.5">
                  <span className="text-[12.5px] font-bold text-[var(--text)]">{item.title}</span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <div className="flex-1 min-w-[220px]">
                      <Field
                        id={`tpl-input-${item.key}`}
                        value={String(form[item.key] || '')}
                        onChange={e => patch(item.key, e.target.value as never)}
                        className="ef-mono text-[12px]"
                      />
                    </div>
                    <Button
                      size="md"
                      variant="outline"
                      onClick={() => setVarPickerTarget(item.key)}
                      className="!px-3 text-[12px]"
                    >
                      选择变量
                    </Button>
                    <Button
                      size="md"
                      variant="outline"
                      disabled={String(form[item.key] || '').trim() === item.defaultTpl}
                      onClick={() => {
                        patch(item.key, item.defaultTpl as never);
                        toast(`${item.title}已恢复默认`);
                      }}
                      className="!px-3 text-[12px]"
                    >
                      默认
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
              {dirtyOrganizer ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <div className="flex items-center gap-2 flex-wrap">
                <Button size="md" variant="outline" onClick={() => void refreshPreview()}>
                  ↻ 预览输出
                </Button>
                <Button
                  size="md"
                  variant="accent"
                  disabled={savingSection === 'organizer' || !dirtyOrganizer}
                  onClick={() =>
                    void saveSection(
                      'organizer',
                      {
                        organize_keep_subtitles: form.organize_keep_subtitles,
                        organize_overwrite: form.organize_overwrite,
                        split_naming_templates: form.split_naming_templates,
                        bd_special_policy: form.bd_special_policy || 'season00',
                        bd_extra_policy: form.bd_extra_policy || 'ignore',
                        bd_theme_music_policy: form.bd_theme_music_policy || 'ignore',
                        dir_movie: form.dir_movie,
                        dir_tv: form.dir_tv,
                        dir_anime: form.dir_anime,
                        tpl_unified: form.tpl_unified,
                        tpl_movie: form.tpl_movie,
                        tpl_tv: form.tpl_tv,
                        tpl_anime_tv: form.tpl_anime_tv,
                        tpl_ova: form.tpl_ova,
                      },
                      '入库目录与命名模板已保存',
                    )
                  }
                >
                  {savingSection === 'organizer' ? '保存中...' : 'APPLY // 保存'}
                </Button>
              </div>
            </div>
          </div>
        </Panel>
        );

        const panelMediaServer = (
        <Panel
          className="cm-panel"
          idx="07"
          title="MEDIA // 媒体库接口"
          tag={dirtyMediaServer ? 'UNSAVED' : form.media_server_url ? 'READY' : 'UNSET'}
          tagTone={dirtyMediaServer ? 'warn' : form.media_server_url ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">媒体库类型</span>
              <OptionGroup
                options={MEDIA_SERVER_OPTIONS}
                value={msType}
                onChange={v => patch('media_server_type', v as MediaServerType)}
              />
            </div>

            <PrefRow
              title="启用库存监控"
              desc={
                <>
                  <div>开启：在电影、剧集与动画频道展示媒体库库存面板与入库统计。</div>
                  <div>关闭：隐藏库存面板与库存统计，仅保留订阅和下载监控。</div>
                </>
              }
              control={
                <Switch
                  checked={form.inventory_monitor_enabled ?? true}
                  onCheckedChange={v => patch('inventory_monitor_enabled', v)}
                />
              }
            />

            <Field
              label="媒体库地址"
              value={form.media_server_url}
              onChange={e => patch('media_server_url', e.target.value)}
              hint="填写 EMBY 或 JELLYFIN 内网地址，用于核查在库状态。"
            />
            <Field
              label="接口访问密钥"
              passwordToggle
              value={form.media_server_api_key}
              onChange={e => patch('media_server_api_key', e.target.value)}
              hint="在媒体服务器后台的 API 密钥页面生成。"
            />

            <div className="flex flex-col gap-2.5 pt-2 border-t border-[var(--border)]">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <span className="text-[12.5px] font-bold text-[var(--text)]">各频道媒体库绑定</span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={libsLoading}
                  onClick={() => void fetchLibraries(true)}
                >
                  {libsLoading ? '拉取中...' : '↻ 拉取媒体库'}
                </Button>
              </div>
              {libsError && <div className="ef-telemetry err">{libsError}</div>}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                {([
                  { key: 'emby_lib_movie' as const, label: '电影媒体库' },
                  { key: 'emby_lib_tv' as const, label: '剧集媒体库' },
                  { key: 'emby_lib_anime' as const, label: '动画媒体库' },
                ]).map(item => (
                  <div key={item.key} className="flex flex-col gap-1.5 min-w-0">
                    <span className="text-[12px] font-bold text-[var(--text-2)]">{item.label}</span>
                    <Dropdown
                      options={libraryOptionsFor(item.key)}
                      value={String(form[item.key] || '')}
                      onChange={v => patch(item.key, v)}
                    />
                  </div>
                ))}
              </div>
              <div className="text-[11.5px] text-[var(--text-3)]">
                点击右上角拉取媒体库可读取当前 EMBY / JELLYFIN 的媒体库列表并在此绑定。
              </div>
            </div>

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              {dirtyMediaServer ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <div className="flex items-center gap-2 flex-wrap">
                <Button size="md" variant="outline" disabled={testing === 'media_server'} onClick={() => void runTest('media_server')}>
                  {testing === 'media_server' ? '检测中...' : '▶ 测试连接'}
                </Button>
                <Button
                  size="md"
                  variant="accent"
                  disabled={savingSection === 'media_server' || !dirtyMediaServer}
                  onClick={() =>
                    void saveSection(
                      'media_server',
                      {
                        media_server_type: form.media_server_type,
                        media_server_url: form.media_server_url,
                        ...secretSavePatch('media_server_api_key'),
                        inventory_monitor_enabled: form.inventory_monitor_enabled ?? true,
                        emby_lib_movie: form.emby_lib_movie || '',
                        emby_lib_tv: form.emby_lib_tv || '',
                        emby_lib_anime: form.emby_lib_anime || '',
                      },
                      '媒体库接口配置已保存',
                    )
                  }
                >
                  {savingSection === 'media_server' ? '保存中...' : 'APPLY // 保存'}
                </Button>
              </div>
            </div>
          </div>
        </Panel>
        );

        const notifyChannel = form.notify_channel || 'ntfy';
        const mailPasswordPayload = (): Record<string, unknown> => {
          const current = form.mail_password || '';
          const previous = saved.mail_password || '';
          if (current === previous) {
            return current === SECRET_KEEP_SENTINEL || saved.mail_has_password
              ? { mail_password: SECRET_KEEP_SENTINEL }
              : {};
          }
          if (!current && (previous || saved.mail_has_password)) {
            return { mail_password: '', clear_mail_password: true };
          }
          return { mail_password: current };
        };

        const panelNtfy = (
        <Panel
          className="cm-panel"
          idx="08"
          title="NOTIFY // 通知推送设置"
          tag={dirtyNtfy ? 'UNSAVED' : form.ntfy_enabled ? (notifyChannel === 'email' ? 'EMAIL' : 'NTFY') : 'OFF'}
          tagTone={dirtyNtfy ? 'warn' : form.ntfy_enabled ? 'ok' : ''}
        >
          <div className="flex flex-col gap-3">
            <PrefRow
              title="启用通知推送"
              desc={
                <>
                  <div>开启：触发出源、命中或入库事件时自动向目标渠道推送通知卡片。</div>
                  <div>关闭：停用推送服务，仅在界面记录状态。</div>
                </>
              }
              control={<Switch checked={form.ntfy_enabled} onCheckedChange={v => patch('ntfy_enabled', v)} />}
            />

            <PrefRow
              title="通知渠道"
              desc="单选使用 NTFY 推送或邮件转发通知。"
              control={
                <OptionGroup
                  options={NOTIFY_CHANNEL_OPTIONS}
                  value={notifyChannel}
                  onChange={v => patch('notify_channel', v)}
                />
              }
            />

            {notifyChannel === 'ntfy' ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <Field
                  label="内网直连地址"
                  value={form.ntfy_host}
                  onChange={e => patch('ntfy_host', e.target.value)}
                  hint="同网络环境下优先使用的推送服务地址。"
                />
                <Field
                  label="公网备用地址"
                  optional
                  value={form.ntfy_base}
                  onChange={e => patch('ntfy_base', e.target.value)}
                  hint="内网不可达时自动回退的外部推送地址。"
                />
                <Field
                  label="推送目标话题"
                  value={form.ntfy_topic}
                  onChange={e => patch('ntfy_topic', e.target.value)}
                  hint="不含空格的订阅主题名称。"
                />
                <Field
                  label="访问鉴权令牌"
                  optional
                  passwordToggle
                  value={form.ntfy_token}
                  onChange={e => patch('ntfy_token', e.target.value)}
                  hint="服务端启用访问控制时填写。"
                />
              </div>
            ) : (
              <div className="flex flex-col gap-3">
                {form.mail_relay_env_configured && (
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="ef-tag ok">RELAY READY // 已接入内网邮件中继</span>
                  </div>
                )}

                <div className={`grid grid-cols-1 ${form.mail_relay_env_configured ? '' : 'sm:grid-cols-2'} gap-3`}>
                  <Field
                    label="通知接收邮箱"
                    type="email"
                    value={form.mail_to || ''}
                    onChange={e => patch('mail_to', e.target.value)}
                    hint="接收通知的目标邮箱地址，多个地址用英文逗号分隔。"
                  />
                  {!form.mail_relay_env_configured && (
                    <Field
                      label="中继服务地址"
                      value={form.mail_relay_host || ''}
                      onChange={e => patch('mail_relay_host', e.target.value)}
                      hint="填写内网邮件中继或外部 SMTP 服务器地址与端口。"
                    />
                  )}
                </div>

                <div className="border border-[var(--border)] bg-[var(--surface-2)]">
                  <button
                    type="button"
                    onClick={() => setShowAdvancedSmtp(v => !v)}
                    className="w-full px-3 py-2 flex items-center justify-between gap-2 text-left cursor-pointer hover:bg-[var(--surface-3)] transition-colors"
                  >
                    <span className="text-[12px] font-bold text-[var(--text-2)]">高级 SMTP 选项</span>
                    <span className="ef-mono text-[11px] text-[var(--text-3)]">
                      {showAdvancedSmtp ? '▲ 收起' : '▼ 展开'}
                    </span>
                  </button>
                  {showAdvancedSmtp && (
                    <div className="p-3 border-t border-[var(--border)] flex flex-col gap-3">
                      <PrefRow
                        title="加密模式"
                        desc="内网邮件中继通常选择无加密，外部 SMTP 按服务商要求选择。"
                        control={
                          <OptionGroup
                            options={MAIL_SECURITY_OPTIONS}
                            value={form.mail_security || 'none'}
                            onChange={v => patch('mail_security', v)}
                          />
                        }
                      />
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {form.mail_relay_env_configured && (
                          <Field
                            label="中继地址覆盖"
                            optional
                            value={form.mail_relay_host || ''}
                            onChange={e => patch('mail_relay_host', e.target.value)}
                            hint="留空沿用环境变量配置的内网邮件中继。"
                          />
                        )}
                        <Field
                          label="自定义发件人"
                          optional
                          value={form.mail_from || ''}
                          onChange={e => patch('mail_from', e.target.value)}
                          hint={form.mail_from_env_configured ? '已配置环境变量发件人，留空即沿用。' : '留空默认复用首个收件邮箱地址。'}
                        />
                        <Field
                          label="主题前缀"
                          optional
                          value={form.mail_subject_prefix || ''}
                          onChange={e => patch('mail_subject_prefix', e.target.value)}
                          hint="附加在通知邮件标题最前方的标识前缀。"
                        />
                        <Field
                          label="SMTP 账号"
                          optional
                          value={form.mail_username || ''}
                          onChange={e => patch('mail_username', e.target.value)}
                          hint="仅外部 SMTP 服务器需要鉴权时填写。"
                        />
                        <Field
                          label="SMTP 密码"
                          optional
                          passwordToggle
                          value={form.mail_password || ''}
                          onChange={e => patch('mail_password', e.target.value)}
                          hint="未修改时保持原密码不变；清空并保存可清除已存密码。"
                        />
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2 flex-wrap">
              {dirtyNtfy ? (
                <span className="ef-mono text-[11px] font-bold text-[var(--warn)]">存在未保存修改</span>
              ) : (
                <span className="ef-mono text-[11px] text-[var(--text-3)]">配置已同步</span>
              )}
              <div className="flex items-center gap-2 flex-wrap">
                <Button size="md" variant="outline" disabled={testing === 'ntfy'} onClick={() => void runTest('ntfy')}>
                  {testing === 'ntfy' ? '发送中...' : '发送测试通知'}
                </Button>
                <Button
                  size="md"
                  variant="accent"
                  disabled={savingSection === 'ntfy' || !dirtyNtfy}
                  onClick={() =>
                    void saveSection(
                      'ntfy',
                      {
                        ntfy_enabled: form.ntfy_enabled,
                        notify_channel: notifyChannel,
                        ntfy_host: form.ntfy_host.trim(),
                        ntfy_base: form.ntfy_base.trim(),
                        ntfy_topic: form.ntfy_topic.trim(),
                        ...secretSavePatch('ntfy_token', true),
                        mail_to: (form.mail_to || '').trim(),
                        mail_relay_host: (form.mail_relay_host || '').trim(),
                        mail_from: (form.mail_from || '').trim(),
                        mail_security: form.mail_security || 'none',
                        mail_username: (form.mail_username || '').trim(),
                        ...mailPasswordPayload(),
                        mail_subject_prefix: (form.mail_subject_prefix || '').trim(),
                      },
                      notifyChannel === 'email' ? '邮件通知推送配置已保存' : 'NTFY 通知推送配置已保存',
                    )
                  }
                >
                  {savingSection === 'ntfy' ? '保存中...' : 'APPLY // 保存'}
                </Button>
              </div>
            </div>
          </div>
        </Panel>
        );

        const ordered = [
          { key: '01', node: panelDisplay, h: 310 },
          { key: '02', node: panelDownloader, h: 560 },
          { key: '03', node: panelMetadata, h: 300 },
          { key: '04', node: panelPolicy, h: 300 },
          { key: '05', node: panelTemplates, h: form.split_naming_templates ? 1050 : 720 },
          { key: '06', node: panelProxy, h: 420 },
          { key: '07', node: panelMediaServer, h: 640 },
          { key: '08', node: panelNtfy, h: 410 },
        ];

        if (!isXl) {
          return <div className="flex flex-col gap-4">{ordered.map(x => <div key={x.key}>{x.node}</div>)}</div>;
        }

        const leftCol: typeof ordered = [];
        const rightCol: typeof ordered = [];
        let leftH = 0;
        let rightH = 0;
        for (const item of ordered) {
          if (leftH <= rightH) {
            leftCol.push(item);
            leftH += item.h;
          } else {
            rightCol.push(item);
            rightH += item.h;
          }
        }

        return (
          <div className="grid grid-cols-2 gap-4 items-start">
            <div className="flex flex-col gap-4 min-w-0">
              {leftCol.map(x => <div key={x.key}>{x.node}</div>)}
            </div>
            <div className="flex flex-col gap-4 min-w-0">
              {rightCol.map(x => <div key={x.key}>{x.node}</div>)}
            </div>
          </div>
        );
      })()}

      {/* Template Variables Picker Modal */}
      <Modal
        open={varPickerTarget !== null}
        onClose={() => setVarPickerTarget(null)}
        title={varPickerTarget ? `VARIABLES // ${TEMPLATE_TITLE_MAP[varPickerTarget]}` : 'VARIABLES'}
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
