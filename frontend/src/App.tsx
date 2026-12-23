import { useCallback, useEffect, useState } from 'react';
import { cinemaApi, setOnAuthRequired } from './api/client';
import type { AuthMeResponse, SystemStatus, UserInfo } from './api/types';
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
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [settingsDirty, setSettingsDirty] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      const st = await cinemaApi.systemStatus();
      setStatus(st);
    } catch {}
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    const nav = NAV_ITEMS.find(n => n.id === activeTab);
    document.title = `${nav?.cn ?? ''} · CINEMA HUB`;
  }, [activeTab]);

  useEffect(() => {
    const fav = document.getElementById('ef-favicon') as HTMLLinkElement | null;
    if (fav) {
      fav.href = theme === 'light' ? '/icons/icon-light-256.png?v=0.3.2' : '/icons/icon-dark-256.png?v=0.3.2';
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
      if (nextTab === activeTab) return;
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
    [activeTab, settingsDirty, confirm],
  );

  const sysMeta = [
    { label: 'ENGINE', value: 'PYTHON 3.12' },
    { label: 'UI', value: 'REACT 19' },
    { label: 'STREAM', value: status?.ntfy_enabled ? 'NTFY' : 'NONE' },
  ];

  return (
    <AppShell
      brandTitle="CINEMA HUB"
      brandVersion={status?.version ? `V${status.version}` : 'V0.3.2'}
      brandSub="ENDFIELD // MEDIA INDEX & ORGANIZER"
      brandIconLight="/icons/icon-light-256.png?v=0.3.2"
      brandIconDark="/icons/icon-dark-256.png?v=0.3.2"
      navItems={NAV_ITEMS}
      activeTab={activeTab}
      onSelectTab={id => {
        void handleSelectTab(id as TabId);
      }}
      theme={theme}
      themePref={themePref}
      onToggleTheme={onToggleTheme}
      topbarRight={
        <AccountMenu
          username={user.username}
          statusTone={status?.qb_configured ? 'ok' : 'warn'}
          onChangeUsername={async nextName => {
            const res = await cinemaApi.changeUsername(nextName);
            onUserUpdated(res.user);
          }}
          onChangePassword={async (curPw, newPw) => {
            const res = await cinemaApi.changePassword(curPw, newPw);
            onUserUpdated(res.user);
          }}
        />
      }
      sysMeta={sysMeta}
    >
      {activeTab === 'movies' && (
        <MediaChannelPage
          key="movies"
          mediaType="movie"
          onGoSettings={() => void handleSelectTab('settings')}
        />
      )}
      {activeTab === 'series' && (
        <MediaChannelPage
          key="series"
          mediaType="tv"
          onGoSettings={() => void handleSelectTab('settings')}
        />
      )}
      {activeTab === 'anime' && (
        <MediaChannelPage
          key="anime"
          mediaType="anime"
          onGoSettings={() => void handleSelectTab('settings')}
        />
      )}
      {activeTab === 'indexers' && <IndexersPage onChanged={loadStatus} />}
      {activeTab === 'settings' && (
        <SettingsPage
          onSaved={loadStatus}
          onLogout={onLogout}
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
    setOnAuthRequired(setupReq => {
      setUser(null);
      setAuthMode(setupReq ? 'setup' : 'login');
    });

    (async () => {
      try {
        const st = await cinemaApi.authStatus();
        if (st.setup_required) {
          setAuthMode('setup');
          return;
        }
      } catch {}
      try {
        const me = await cinemaApi.authMe();
        onAuthed(me);
      } catch {
        setAuthMode(prev => (prev === 'setup' ? 'setup' : 'login'));
      }
    })();

    return () => setOnAuthRequired(null);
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
        INITIALIZING CINEMA HUB TERMINAL...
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

export default function App() {
  return (
    <ToastProvider position="top-center">
      <DialogProvider>
        <CinemaHubInner />
      </DialogProvider>
    </ToastProvider>
  );
}
