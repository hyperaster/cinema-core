import { Component, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { cinemaApi, setOnAuthRequired } from './api/client';
import type { AuthMeResponse, BrowseLayout, CardDensity, PosterPageSize, SystemStatus, UserInfo } from './api/types';
import { MediaChannelPage } from './components/cinema/MediaChannelPage';
import {
  AccountMenu,
  AppShell,
  DialogProvider,
  ToastProvider,
  useDialog,
  type NavItem,
} from './components/endfield';
import { AuthGate } from './features/auth/AuthGate';
import { useNavHistory } from './hooks/useNavHistory';
import { useTheme, type ThemeMode, type ThemePref } from './hooks/useTheme';
import { IndexersPage } from './pages/IndexersPage';
import { SettingsPage } from './pages/SettingsPage';

type TabId = 'movies' | 'series' | 'anime' | 'indexers' | 'settings';

const VALID_TABS: readonly TabId[] = ['movies', 'series', 'anime', 'indexers', 'settings'];

function parseTabFromHash(hash: string): TabId {
  try {
    const seg = hash.replace(/^#\/?/, '').split('/')[0] as TabId;
    if (VALID_TABS.includes(seg)) return seg;
  } catch {}
  return 'movies';
}

const NAV_ITEMS: NavItem[] = [
  { id: 'movies', idx: '01', cn: '电影频道', mobileCn: '电影', en: 'MOVIES', crumb: '01 // 电影频道 MOVIES' },
  { id: 'series', idx: '02', cn: '剧集频道', mobileCn: '剧集', en: 'SERIES', crumb: '02 // 剧集频道 SERIES' },
  { id: 'anime', idx: '03', cn: '动画频道', mobileCn: '动画', en: 'ANIME', crumb: '03 // 动画频道 ANIME' },
  { id: 'indexers', idx: '04', cn: '索引管理', mobileCn: '索引', en: 'INDEXERS', crumb: '04 // 索引管理 INDEXERS' },
  { id: 'settings', idx: '05', cn: '系统设置', mobileCn: '设置', en: 'SETTINGS', crumb: '05 // 系统设置 SETTINGS' },
];

const DISPLAY_PREFS_KEY = 'cmhub_display_prefs_v1';
const VALID_PAGE_SIZES: readonly PosterPageSize[] = [30, 50, 80, 100];

function sanitizePageSize(v: unknown): PosterPageSize {
  const n = Number(v);
  if ((VALID_PAGE_SIZES as readonly number[]).includes(n)) return n as PosterPageSize;
  return 30;
}

function sanitizeCardDensity(v: unknown): CardDensity {
  if (v === 'comfortable' || v === 'compact') return v;
  return 'standard';
}

function loadCachedDisplayPrefs(): {
  browseLayout: BrowseLayout;
  cardDensity: CardDensity;
  pageSize: PosterPageSize;
} {
  try {
    const raw = localStorage.getItem(DISPLAY_PREFS_KEY);
    if (raw) {
      const p = JSON.parse(raw) as { browseLayout?: string; cardDensity?: string; pageSize?: number };
      return {
        browseLayout: p.browseLayout === 'waterfall' ? 'waterfall' : 'pagination',
        cardDensity: sanitizeCardDensity(p.cardDensity),
        pageSize: sanitizePageSize(p.pageSize),
      };
    }
  } catch {}
  return { browseLayout: 'pagination', cardDensity: 'standard', pageSize: 30 };
}

function CinemaHubWorkspace({
  user,
  theme,
  themePref,
  onToggleTheme,
  onUserUpdated,
  onLogout,
}: {
  user: UserInfo;
  theme: ThemeMode;
  themePref: ThemePref;
  onToggleTheme: () => void;
  onUserUpdated: (u: UserInfo) => void;
  onLogout: () => Promise<void>;
}) {
  const { confirm } = useDialog();
  const [activeTab, setActiveTab] = useState<TabId>(() => parseTabFromHash(window.location.hash));
  const [channelResetTick, setChannelResetTick] = useState(0);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [displayPrefs, setDisplayPrefs] = useState(loadCachedDisplayPrefs);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const statusSeqRef = useRef(0);

  const visibleNavItems = useMemo(
    () => (user.is_admin ? NAV_ITEMS : NAV_ITEMS.filter(n => n.id !== 'indexers' && n.id !== 'settings')),
    [user.is_admin],
  );

  const applyDisplayPrefs = useCallback(
    (browseLayout: BrowseLayout, pageSize: PosterPageSize, cardDensity: CardDensity = 'standard') => {
      const next = {
        browseLayout: browseLayout === 'waterfall' ? ('waterfall' as const) : ('pagination' as const),
        cardDensity: sanitizeCardDensity(cardDensity),
        pageSize: sanitizePageSize(pageSize),
      };
      setDisplayPrefs(next);
      try {
        localStorage.setItem(DISPLAY_PREFS_KEY, JSON.stringify(next));
      } catch {}
    },
    [],
  );

  const loadStatus = useCallback(async () => {
    const seq = ++statusSeqRef.current;
    try {
      const st = await cinemaApi.systemStatus();
      if (seq !== statusSeqRef.current) return;
      setStatus(st);
      if (st.browse_layout || st.page_size || st.card_density) {
        applyDisplayPrefs(
          st.browse_layout === 'waterfall' ? 'waterfall' : 'pagination',
          sanitizePageSize(st.page_size),
          sanitizeCardDensity(st.card_density),
        );
      }
    } catch {}
  }, [applyDisplayPrefs]);

  useEffect(() => {
    void loadStatus();
    const timer = window.setInterval(() => {
      void loadStatus();
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [loadStatus]);

  useEffect(() => {
    const nav = NAV_ITEMS.find(n => n.id === activeTab);
    document.title = `${nav?.cn ?? ''} · CINEMA HUB`;
  }, [activeTab]);

  useEffect(() => {
    if (!user.is_admin && (activeTab === 'indexers' || activeTab === 'settings')) {
      setActiveTab('movies');
    }
  }, [user.is_admin, activeTab]);

  useEffect(() => {
    const fav = document.getElementById('ef-favicon') as HTMLLinkElement | null;
    if (fav) {
      fav.href = theme === 'light' ? '/icons/icon-light-256.png?v=0.6.1' : '/icons/icon-dark-256.png?v=0.6.1';
    }
  }, [theme]);

  const routeHash = activeTab === 'movies' ? '' : `#/${activeTab}`;

  const handleExternalHash = useCallback((hash: string) => {
    setActiveTab(parseTabFromHash(hash));
  }, []);

  useNavHistory(
    [{ id: 'tab', active: activeTab !== 'movies', onBack: () => setActiveTab('movies') }],
    routeHash,
    handleExternalHash,
  );

  const handleSelectTab = useCallback(
    async (nextTab: TabId) => {
      if (nextTab === activeTab) {
        if (activeTab === 'movies' || activeTab === 'series' || activeTab === 'anime') {
          setChannelResetTick(t => t + 1);
          window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
        }
        return;
      }
      if (!user.is_admin && (nextTab === 'indexers' || nextTab === 'settings')) return;
      if (activeTab === 'settings' && settingsDirty) {
        const ok = await confirm({
          title: '存在未保存的系统设置',
          message: '当前页面仍有未保存的配置改动，离开后这些改动将丢失，确认离开？',
          confirmLabel: '放弃改动并离开',
          danger: true,
        });
        if (!ok) return;
        setSettingsDirty(false);
      }
      setActiveTab(nextTab);
      window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
    },
    [activeTab, settingsDirty, confirm, user.is_admin],
  );

  const sysMeta = [
    { label: 'ENGINE', value: 'PYTHON 3.12' },
    { label: 'UI', value: 'REACT 19' },
    { label: 'STREAM', value: status?.ntfy_enabled ? (status.notify_channel === 'email' ? 'EMAIL' : 'NTFY') : 'NONE' },
  ];

  const dlOffline = Boolean(status?.qb_configured && status?.downloader_healthy === false);

  return (
    <AppShell
      brandTitle="CINEMA HUB"
      brandVersion={status?.version ? `V${status.version}` : 'V0.6.3'}
      brandSub="ENDFIELD // MEDIA INDEX & ORGANIZER"
      brandIconLight="/icons/icon-light-256.png?v=0.6.1"
      brandIconDark="/icons/icon-dark-256.png?v=0.6.1"
      navItems={visibleNavItems}
      activeTab={activeTab}
      onSelectTab={id => {
        void handleSelectTab(id as TabId);
      }}
      theme={theme}
      themePref={themePref}
      onToggleTheme={onToggleTheme}
      topbarRight={
        <div className="flex items-center gap-2">
          {dlOffline && (
            <button
              type="button"
              title={status?.downloader_error || '下载器心跳检测异常，点击前往系统设置排查'}
              onClick={() => void handleSelectTab('settings')}
              className="ef-pressable ef-mono text-[10.5px] font-extrabold px-2 py-1 border border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)] cursor-pointer whitespace-nowrap"
            >
              DL OFFLINE
            </button>
          )}
          <AccountMenu
            username={user.username}
            statusTone={status?.qb_configured && status?.downloader_healthy !== false ? 'ok' : 'warn'}
            onChangeUsername={async nextName => {
              const res = await cinemaApi.changeUsername(nextName);
              onUserUpdated(res.user);
            }}
            onChangePassword={async (curPw, newPw) => {
              const res = await cinemaApi.changePassword(curPw, newPw);
              onUserUpdated(res.user);
            }}
            onLogout={onLogout}
          />
        </div>
      }
      sysMeta={sysMeta}
    >
      {activeTab === 'movies' && (
        <MediaChannelPage
          key="movies"
          mediaType="movie"
          browseLayout={displayPrefs.browseLayout}
          cardDensity={displayPrefs.cardDensity}
          pageSize={displayPrefs.pageSize}
          inventoryMonitorEnabled={status?.inventory_monitor_enabled ?? true}
          resetTick={channelResetTick}
          onGoSettings={() => void handleSelectTab('settings')}
        />
      )}
      {activeTab === 'series' && (
        <MediaChannelPage
          key="series"
          mediaType="tv"
          browseLayout={displayPrefs.browseLayout}
          cardDensity={displayPrefs.cardDensity}
          pageSize={displayPrefs.pageSize}
          inventoryMonitorEnabled={status?.inventory_monitor_enabled ?? true}
          resetTick={channelResetTick}
          onGoSettings={() => void handleSelectTab('settings')}
        />
      )}
      {activeTab === 'anime' && (
        <MediaChannelPage
          key="anime"
          mediaType="anime"
          browseLayout={displayPrefs.browseLayout}
          cardDensity={displayPrefs.cardDensity}
          pageSize={displayPrefs.pageSize}
          inventoryMonitorEnabled={status?.inventory_monitor_enabled ?? true}
          resetTick={channelResetTick}
          onGoSettings={() => void handleSelectTab('settings')}
        />
      )}
      {activeTab === 'indexers' && user.is_admin && <IndexersPage onChanged={loadStatus} />}
      {activeTab === 'settings' && user.is_admin && (
        <SettingsPage
          onSaved={loadStatus}
          onDisplayChanged={applyDisplayPrefs}
          onDirtyChange={setSettingsDirty}
        />
      )}
    </AppShell>
  );
}

function CinemaHubInner() {
  const { pref: themePref, theme, cycleTheme } = useTheme('cmhub_theme_v1');
  const [authMode, setAuthMode] = useState<'loading' | 'setup' | 'login' | 'authed'>('loading');
  const [user, setUser] = useState<UserInfo | null>(null);

  const onAuthed = useCallback((data: AuthMeResponse) => {
    setUser(data.user);
    setAuthMode('authed');
  }, []);

  useEffect(() => {
    let active = true;
    setOnAuthRequired(setupReq => {
      if (!active) return;
      setUser(null);
      setAuthMode(setupReq ? 'setup' : 'login');
    });

    (async () => {
      try {
        const st = await cinemaApi.authStatus();
        if (!active) return;
        if (st.setup_required) {
          setAuthMode('setup');
          return;
        }
      } catch {}
      if (!active) return;
      try {
        const me = await cinemaApi.authMe();
        if (!active) return;
        onAuthed(me);
      } catch {
        if (active) setAuthMode(prev => (prev === 'setup' ? 'setup' : 'login'));
      }
    })();

    return () => {
      active = false;
      setOnAuthRequired(null);
    };
  }, [onAuthed]);

  const handleLogout = useCallback(async () => {
    await cinemaApi.authLogout();
    setUser(null);
    setAuthMode('login');
  }, []);

  if (authMode === 'setup' || authMode === 'login') {
    return <AuthGate mode={authMode} theme={theme} onAuthed={onAuthed} />;
  }

  if (authMode === 'loading' || !user) {
    return (
      <div className="fixed inset-0 bg-[var(--bg)] grid place-items-center ef-mono text-[12px] text-[var(--text-3)]">
        正在初始化系统终端...
      </div>
    );
  }

  return (
    <CinemaHubWorkspace
      user={user}
      theme={theme}
      themePref={themePref}
      onToggleTheme={cycleTheme}
      onUserUpdated={setUser}
      onLogout={handleLogout}
    />
  );
}

class CinemaErrorBoundary extends Component<
  { children: ReactNode },
  { hasError: boolean; message: string }
> {
  constructor(props: { children: ReactNode }) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, message: error?.message || '界面渲染异常' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="fixed inset-0 bg-[var(--bg)] grid place-items-center p-6">
          <div className="max-w-[460px] w-full bg-[var(--surface)] border border-[var(--danger)] p-5 flex flex-col gap-3">
            <div className="ef-mono text-[11px] font-extrabold text-[var(--danger)]">
              RENDER GUARD // 界面异常恢复
            </div>
            <div className="text-[13px] text-[var(--text-2)] break-words">
              {this.state.message}
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => this.setState({ hasError: false, message: '' })}
                className="ef-btn-accent px-3.5 py-1.5 text-[12px] font-extrabold cursor-pointer"
              >
                重试恢复
              </button>
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="px-3.5 py-1.5 text-[12px] font-bold border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)] cursor-pointer"
              >
                刷新页面
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function App() {
  return (
    <CinemaErrorBoundary>
      <ToastProvider position="top-center">
        <DialogProvider>
          <CinemaHubInner />
        </DialogProvider>
      </ToastProvider>
    </CinemaErrorBoundary>
  );
}
