export type MediaType = 'movie' | 'tv' | 'anime';
export type AnimeKind = 'tv' | 'movie' | 'ova';
export type IndexerAdapter = 'rss' | 'torznab' | 'yaml';
export type DownloaderType = 'qbittorrent' | 'transmission' | 'aria2' | 'deluge';
export type MediaServerType = 'emby' | 'jellyfin';
export type BrowseLayout = 'pagination' | 'waterfall';
export type CardDensity = 'comfortable' | 'standard' | 'compact';
export type PosterPageSize = 30 | 50 | 80 | 100;

export interface UserInfo {
  id: number;
  username: string;
  is_admin: boolean;
  created_at: number;
  updated_at: number;
}

export interface AuthMeResponse {
  user: UserInfo;
}

export interface IndexerItem {
  id: number;
  name: string;
  adapter_type: IndexerAdapter;
  enabled: boolean;
  categories: MediaType[];
  base_url: string;
  api_key_set: boolean;
  api_key?: string;
  rss_url: string;
  yaml_content: string;
  use_proxy: boolean;
  priority: number;
  timeout_sec: number;
  last_status: string;
  last_error: string;
  last_latency_ms: number;
  last_checked_at: number;
  created_at: number;
  updated_at: number;
}

export interface IndexerPayload {
  name: string;
  adapter_type: IndexerAdapter;
  enabled: boolean;
  categories: MediaType[];
  base_url: string;
  api_key?: string;
  clear_api_key?: boolean;
  rss_url: string;
  yaml_content: string;
  use_proxy: boolean;
  priority: number;
  timeout_sec: number;
}

export interface TorrentResult {
  title: string;
  download_url: string;
  magnet_url: string;
  info_hash: string;
  details_url: string;
  size_bytes: number;
  seeders: number;
  leechers: number;
  published_at: number;
  indexer_id: number;
  indexer_name: string;
  category: string;
  subgroup: string;
  resolution: string;
  codec: string;
  is_pack: boolean;
  pack_label?: string;
  season?: number | null;
  episode?: number | null;
  episode_offset?: number;
  is_ova?: boolean;
  score: number;
  live_verified?: boolean;
}

export interface SubgroupTorrentGroup {
  subgroup: string;
  label: string;
  is_named: boolean;
  count: number;
  episode_count: number;
  pack_count: number;
  max_seeders: number;
  resolutions: string[];
  indexers: string[];
  rss_url?: string;
  episode_offset?: number;
  items: TorrentResult[];
}

export interface SmartSearchResponse {
  results: TorrentResult[];
  groups: SubgroupTorrentGroup[];
  stats: IndexerSearchStat[];
  queries: string[];
  message: string;
}

export interface IndexerSearchStat {
  indexer_id: number;
  indexer_name: string;
  ok: boolean;
  count: number;
  latency_ms: number;
  error: string;
  queries?: string[];
}

export interface MediaItem {
  source: 'tmdb' | 'bangumi';
  media_type: MediaType;
  anime_kind: '' | AnimeKind;
  tmdb_id: string;
  imdb_id?: string;
  bgm_id: string;
  title: string;
  original_title: string;
  english_title?: string;
  aliases?: string[];
  year: string;
  release_date: string;
  rating: number;
  rank?: number;
  overview: string;
  poster_url: string;
  eps?: number;
  season_episode_count?: number;
  season_episode_offset?: number;
  platform?: string;
  tags?: string[];
  genres?: string[];
  regions?: string[];
  status?: string;
  release_status?: 'upcoming' | 'theatrical' | 'released' | 'airing' | 'ended';
  in_library?: boolean;
  is_completed?: boolean;
  runtime?: number;
  number_of_episodes?: number;
  seasons?: Array<{
    season_number: number;
    name: string;
    episode_count: number;
    air_date: string;
    episode_offset?: number;
  }>;
}

export interface FilterChoice {
  id: string;
  name: string;
}

export interface DiscoverFiltersMeta {
  genres?: FilterChoice[];
  regions?: FilterChoice[];
  tags?: FilterChoice[];
  kinds?: FilterChoice[];
  charts: FilterChoice[];
  periods?: FilterChoice[];
  sorts: FilterChoice[];
}

export interface DiscoverResponse {
  items: MediaItem[];
  page: number;
  page_size?: number;
  total_pages: number;
  total_results: number;
  filters: DiscoverFiltersMeta;
}

export interface AnimeCalendarGroup {
  weekday_id: number;
  weekday_cn: string;
  weekday_en: string;
  items: MediaItem[];
}

export interface MediaServerLibrary {
  id: string;
  name: string;
  collection_type: string;
  locations: string[];
}

export interface InventoryItem {
  id: string;
  name: string;
  original_title: string;
  item_type: string;
  year: string;
  rating: number;
  tmdb_id: string;
  bgm_id: string;
  imdb_id: string;
  path: string;
  overview: string;
  date_created: string;
  episode_count: number;
  has_poster: boolean;
  poster_url: string;
}

export interface InventoryResponse {
  enabled: boolean;
  configured: boolean;
  library_id?: string;
  library_name?: string;
  items: InventoryItem[];
  total: number;
  total_all?: number;
  page: number;
  page_size: number;
  total_pages: number;
  message?: string;
  error?: string;
}

export interface ChannelDownloadItem {
  task_id: number;
  title: string;
  torrent_name: string;
  torrent_hash: string;
  torrent_tag?: string;
  status: string;
  target_path: string;
  error_msg: string;
  season: number;
  episode: number;
  created_at: number;
  updated_at: number;
  media_type?: MediaType;
  in_downloader: boolean;
  orphan_in_downloader: boolean;
  missing_in_downloader: boolean;
  dl_state: string;
  dl_state_label: string;
  dl_hint: string;
  dl_warning: boolean;
  dlspeed: number;
  upspeed: number;
  num_seeds: number;
  num_leechs: number;
  eta: number;
  tags: string;
  category: string;
  progress: number;
  size_bytes: number;
  save_path: string;
  content_path: string;
}

export interface ChannelDownloadsResponse {
  media_type?: MediaType;
  channel_tag: string;
  auto_delete_completed: boolean;
  auto_delete_organized_task?: boolean;
  downloader_configured: boolean;
  downloader_ok: boolean;
  downloader_error: string;
  counts: {
    live_active: number;
    warning: number;
    organized: number;
    orphan: number;
    total: number;
  };
  items: ChannelDownloadItem[];
  organize_logs?: OrganizeLog[];
}

export interface MediaKpiSummary {
  downloading: number;
  pending_organize: number;
  failed_manual?: number;
  organized: number;
  indexers: number;
  sub_total?: number;
  sub_active: number;
  sub_completed: number;
  sub_stalled: number;
  seasonal_total?: number;
  anime_kinds: { tv: number; movie: number; ova: number };
  inventory_enabled?: boolean;
  inventory_bound?: boolean;
  inventory_total?: number | null;
  channel_tag?: string;
}

export interface DownloadTask {
  id: number;
  torrent_hash: string;
  torrent_tag: string;
  torrent_name: string;
  media_type: MediaType;
  anime_kind: '' | AnimeKind;
  tmdb_id: string;
  bgm_id: string;
  title: string;
  original_title: string;
  year: string;
  poster_url: string;
  season: number;
  episode: number;
  episode_offset: number;
  is_season_pack: boolean;
  indexer_id: number;
  indexer_name: string;
  download_url: string;
  save_path: string;
  target_path: string;
  organize_mode: 'hardlink' | 'move' | 'copy';
  status: 'queued' | 'downloading' | 'organizing' | 'organized' | 'failed' | 'manual';
  progress: number;
  size_bytes: number;
  error_msg: string;
  files: Array<{ src: string; dst: string; mode: string; type: string; season?: number; episode?: number }>;
  created_at: number;
  updated_at: number;
}

export interface OrganizeLog {
  id: number;
  task_id: number;
  media_type: MediaType;
  anime_kind: string;
  src_path: string;
  dst_path: string;
  mode: string;
  status: string;
  message: string;
  created_at: number;
}

export interface SettingsData {
  browse_layout: BrowseLayout;
  card_density: CardDensity;
  page_size: PosterPageSize;
  proxy_enabled: boolean;
  proxy_url: string;
  tmdb_api_key: string;
  tmdb_api_key_set?: boolean;
  tmdb_language: string;
  tmdb_use_proxy: boolean;
  bgm_token: string;
  bgm_token_set?: boolean;
  bgm_use_proxy: boolean;
  downloader_type: DownloaderType;
  qb_url: string;
  qb_username: string;
  qb_password: string;
  qb_password_set?: boolean;
  qb_category: string;
  qb_tag_movie?: string;
  qb_tag_tv?: string;
  qb_tag_anime?: string;
  qb_save_root: string;
  qb_remote_root: string;
  qb_poll_interval_sec: number;
  qb_auto_delete_completed: boolean;
  auto_delete_organized_task?: boolean;
  organize_overwrite: boolean;
  organize_keep_subtitles: boolean;
  organize_min_video_mb: number;
  bd_special_policy?: 'season00' | 'ignore';
  bd_extra_policy?: 'ignore' | 'extras';
  bd_theme_music_policy?: 'ignore' | 'theme_music';
  dir_movie: string;
  dir_tv: string;
  dir_anime: string;
  split_naming_templates: boolean;
  tpl_unified: string;
  tpl_movie: string;
  tpl_tv: string;
  tpl_anime_tv: string;
  tpl_series: string;
  tpl_ova: string;
  sub_poll_minutes: number;
  stalled_days: number;
  global_exclude_keywords: string[];
  media_server_type: MediaServerType;
  media_server_url: string;
  media_server_api_key: string;
  media_server_api_key_set?: boolean;
  inventory_monitor_enabled: boolean;
  emby_lib_movie: string;
  emby_lib_tv: string;
  emby_lib_anime: string;
  ntfy_enabled: boolean;
  notify_channel?: 'ntfy' | 'email';
  ntfy_host: string;
  ntfy_base: string;
  ntfy_topic: string;
  ntfy_token: string;
  ntfy_token_set?: boolean;
  mail_to?: string;
  mail_relay_host?: string;
  mail_from?: string;
  mail_security?: 'none' | 'starttls' | 'ssl';
  mail_username?: string;
  mail_password?: string;
  mail_subject_prefix?: string;
  mail_relay_env_configured?: boolean;
  mail_from_env_configured?: boolean;
  mail_has_password?: boolean;
}

export interface SystemStatus {
  app: string;
  version: string;
  qb_configured: boolean;
  downloader_healthy?: boolean | null;
  downloader_error?: string;
  downloader_checked_at?: number;
  tmdb_configured: boolean;
  proxy_enabled: boolean;
  ntfy_enabled: boolean;
  notify_channel?: 'ntfy' | 'email';
  media_server_configured?: boolean;
  inventory_monitor_enabled?: boolean;
  qb_auto_delete_completed?: boolean;
  auto_delete_organized_task?: boolean;
  qb_tag_movie?: string;
  qb_tag_tv?: string;
  qb_tag_anime?: string;
  emby_lib_movie?: string;
  emby_lib_tv?: string;
  emby_lib_anime?: string;
  browse_layout?: BrowseLayout;
  card_density?: CardDensity;
  page_size?: PosterPageSize;
  indexers_total: number;
  indexers_enabled: number;
  default_templates?: {
    tpl_unified: string;
    tpl_movie: string;
    tpl_tv: string;
    tpl_anime_tv: string;
    tpl_series: string;
    tpl_ova: string;
  };
}

export type SubscriptionStatus = 'ongoing' | 'completed' | 'paused';

export interface SubscriptionLibraryStatus {
  configured: boolean;
  in_library: boolean;
  complete: boolean;
  caught_up?: boolean;
  item_id?: string;
  episode_count: number;
  episodes: number[];
  missing: number[];
  summary: string;
}

export interface SubscriptionItem {
  id: number;
  media_type: MediaType;
  anime_kind: '' | AnimeKind;
  tmdb_id: string;
  bgm_id: string;
  title: string;
  original_title: string;
  year: string;
  poster_url: string;
  season: number;
  total_episodes: number;
  current_episode: number;
  episode_offset: number;
  status: SubscriptionStatus;
  enabled: boolean;
  indexer_ids: number[];
  rss_url: string;
  subgroup: string;
  include_rules: string[];
  exclude_rules: string[];
  last_episode_at: number;
  last_checked_at: number;
  is_stalled: boolean;
  days_since_update: number;
  library_status?: SubscriptionLibraryStatus;
  created_at: number;
  updated_at: number;
}

export interface SubscriptionPayload {
  media_type: MediaType;
  anime_kind?: '' | AnimeKind;
  tmdb_id?: string;
  bgm_id?: string;
  title: string;
  original_title?: string;
  year?: string;
  poster_url?: string;
  season?: number;
  total_episodes?: number;
  current_episode?: number;
  episode_offset?: number;
  status?: SubscriptionStatus;
  enabled?: boolean;
  indexer_ids?: number[];
  rss_url?: string;
  subgroup?: string;
  include_rules?: string[];
  exclude_rules?: string[];
}
