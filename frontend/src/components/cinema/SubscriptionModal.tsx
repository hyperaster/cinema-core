import { useEffect, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  AnimeKind,
  MediaItem,
  SubscriptionItem,
  SubscriptionPayload,
  SubscriptionStatus,
} from '../../api/types';
import { Button, Field, Modal, OptionGroup, PrefRow, Switch, useToast } from '../endfield';

interface SubscriptionModalProps {
  open: boolean;
  mediaType: 'tv' | 'anime';
  editing: SubscriptionItem | null;
  seedMedia?: MediaItem | null;
  onClose: () => void;
  onSaved: () => void;
}

export function SubscriptionModal({
  open,
  mediaType,
  editing,
  seedMedia,
  onClose,
  onSaved,
}: SubscriptionModalProps) {
  const { toast } = useToast();

  const [title, setTitle] = useState('');
  const [originalTitle, setOriginalTitle] = useState('');
  const [year, setYear] = useState('');
  const [posterUrl, setPosterUrl] = useState('');
  const [tmdbId, setTmdbId] = useState('');
  const [bgmId, setBgmId] = useState('');
  const [animeKind, setAnimeKind] = useState<AnimeKind>('tv');
  const [season, setSeason] = useState(1);
  const [totalEpisodes, setTotalEpisodes] = useState(0);
  const [currentEpisode, setCurrentEpisode] = useState(0);
  const [episodeOffset, setEpisodeOffset] = useState(0);
  const [status, setStatus] = useState<SubscriptionStatus>('ongoing');
  const [enabled, setEnabled] = useState(true);
  const [subgroup, setSubgroup] = useState('');
  const [rssUrl, setRssUrl] = useState('');
  const [includeText, setIncludeText] = useState('');
  const [excludeText, setExcludeText] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (editing) {
      setTitle(editing.title);
      setOriginalTitle(editing.original_title);
      setYear(editing.year);
      setPosterUrl(editing.poster_url);
      setTmdbId(editing.tmdb_id);
      setBgmId(editing.bgm_id);
      setAnimeKind((editing.anime_kind as AnimeKind) || 'tv');
      setSeason(editing.season || 1);
      setTotalEpisodes(editing.total_episodes || 0);
      setCurrentEpisode(editing.current_episode || 0);
      setEpisodeOffset(editing.episode_offset || 0);
      setStatus(editing.status);
      setEnabled(editing.enabled);
      setSubgroup(editing.subgroup || '');
      setRssUrl(editing.rss_url || '');
      setIncludeText((editing.include_rules || []).join(', '));
      setExcludeText((editing.exclude_rules || []).join(', '));
    } else if (seedMedia) {
      setTitle(seedMedia.title || '');
      setOriginalTitle(seedMedia.original_title || seedMedia.title || '');
      setYear(seedMedia.year || '');
      setPosterUrl(seedMedia.poster_url || '');
      setTmdbId(seedMedia.tmdb_id || '');
      setBgmId(seedMedia.bgm_id || '');
      setAnimeKind((seedMedia.anime_kind as AnimeKind) || 'tv');
      const firstSeason = seedMedia.seasons?.[0];
      setSeason(firstSeason?.season_number || 1);
      setTotalEpisodes(firstSeason?.episode_count || seedMedia.eps || seedMedia.number_of_episodes || 0);
      setCurrentEpisode(0);
      setEpisodeOffset(0);
      setStatus(seedMedia.is_completed ? 'completed' : 'ongoing');
      setEnabled(!seedMedia.is_completed);
      setSubgroup('');
      setRssUrl('');
      setIncludeText('');
      setExcludeText('');
    } else {
      setTitle('');
      setOriginalTitle('');
      setYear('');
      setPosterUrl('');
      setTmdbId('');
      setBgmId('');
      setAnimeKind('tv');
      setSeason(1);
      setTotalEpisodes(0);
      setCurrentEpisode(0);
      setEpisodeOffset(0);
      setStatus('ongoing');
      setEnabled(true);
      setSubgroup('');
      setRssUrl('');
      setIncludeText('');
      setExcludeText('');
    }
  }, [open, editing, seedMedia]);

  const handleSave = async () => {
    if (!title.trim()) {
      toast('请填写作品标题');
      return;
    }
    setSaving(true);
    try {
      const splitRules = (txt: string) =>
        txt
          .split(/[,，\n]/)
          .map(s => s.trim())
          .filter(Boolean);

      const payload: SubscriptionPayload = {
        media_type: mediaType,
        anime_kind: mediaType === 'anime' ? animeKind : '',
        tmdb_id: tmdbId.trim(),
        bgm_id: bgmId.trim(),
        title: title.trim(),
        original_title: (originalTitle || title).trim(),
        year: year.trim(),
        poster_url: posterUrl.trim(),
        season: Math.max(0, Number(season) || 1),
        total_episodes: Math.max(0, Number(totalEpisodes) || 0),
        current_episode: Math.max(0, Number(currentEpisode) || 0),
        episode_offset: Number(episodeOffset) || 0,
        status,
        enabled,
        subgroup: subgroup.trim(),
        rss_url: rssUrl.trim(),
        include_rules: splitRules(includeText),
        exclude_rules: splitRules(excludeText),
      };

      if (editing) {
        await cinemaApi.updateSubscription(editing.id, payload);
        toast('订阅规则已更新');
      } else {
        await cinemaApi.createSubscription(payload);
        toast(mediaType === 'anime' ? '已加入追番订阅' : '已加入剧集订阅');
      }
      onSaved();
      onClose();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={editing ? 'EDIT // 编辑订阅规则' : 'SUBSCRIBE // 新增追更订阅'}
      kicker={mediaType === 'anime' ? 'ANIME SUBSCRIPTION' : 'SERIES SUBSCRIPTION'}
      size="lg"
      dismissOnBackdrop={false}
      footer={
        <div className="w-full flex items-center justify-end gap-2">
          <Button size="sm" variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button size="sm" variant="accent" disabled={saving} onClick={() => void handleSave()}>
            {saving ? '保存中...' : '保存'}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-3.5">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field
            label="TITLE // 作品中文标题"
            value={title}
            onChange={e => setTitle(e.target.value)}
            required
          />
          <Field
            label="ORIGINAL // 原名（用于命名模板）"
            value={originalTitle}
            onChange={e => setOriginalTitle(e.target.value)}
          />
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <Field label="YEAR // 年份" value={year} onChange={e => setYear(e.target.value)} />
          <Field
            label="SEASON // 季号"
            type="number"
            min={0}
            value={season}
            onChange={e => setSeason(Number(e.target.value) || 0)}
          />
          <Field
            label="CURRENT // 已收至集"
            type="number"
            min={0}
            value={currentEpisode}
            onChange={e => setCurrentEpisode(Number(e.target.value) || 0)}
          />
          <Field
            label="TOTAL // 总集数"
            type="number"
            min={0}
            value={totalEpisodes}
            onChange={e => setTotalEpisodes(Number(e.target.value) || 0)}
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {mediaType === 'anime' && (
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-bold text-[var(--text)]">ANIME KIND // 动画形态</span>
              <OptionGroup
                options={[
                  { value: 'tv', label: 'TV 番剧' },
                  { value: 'movie', label: '剧场版' },
                  { value: 'ova', label: 'OVA' },
                ]}
                value={animeKind}
                onChange={v => setAnimeKind(v as AnimeKind)}
              />
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <span className="text-[12.5px] font-bold text-[var(--text)]">STATUS // 订阅状态</span>
            <OptionGroup
              options={[
                { value: 'ongoing', label: '连载中' },
                { value: 'completed', label: '已完结' },
                { value: 'paused', label: '已暂停' },
              ]}
              value={status}
              onChange={v => setStatus(v as SubscriptionStatus)}
            />
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <Field
            label="SUBGROUP // 限定字幕组"
            value={subgroup}
            onChange={e => setSubgroup(e.target.value)}
            hint="留空则不限制字幕组。"
          />
          <Field
            label="OFFSET // 集数偏移"
            type="number"
            value={episodeOffset}
            onChange={e => setEpisodeOffset(Number(e.target.value) || 0)}
            hint="用于续季累计集号校准。"
          />
          <PrefRow
            title="自动轮询追更"
            desc={
              <>
                <div>开启：定时巡检并自动推送新集下载。</div>
                <div>关闭：仅保留台账记录不自动抓取。</div>
              </>
            }
            control={<Switch checked={enabled} onCheckedChange={setEnabled} />}
          />
        </div>

        <Field
          label="DEDICATED RSS // 专属 RSS 订阅地址（可选）"
          value={rssUrl}
          onChange={e => setRssUrl(e.target.value)}
          hint="留空时自动使用索引管理中对应频道的已启用索引器按标题检索；填写后优先直接轮询该专属 RSS 源。"
        />

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field
            label="INCLUDE // 必须命中关键词（可选）"
            value={includeText}
            onChange={e => setIncludeText(e.target.value)}
            hint="多个关键词以英文逗号分隔，需同时命中。"
          />
          <Field
            label="EXCLUDE // 排除关键词（可选）"
            value={excludeText}
            onChange={e => setExcludeText(e.target.value)}
            hint="多个关键词以英文逗号分隔，命中任意一项即跳过。"
          />
        </div>
      </div>
    </Modal>
  );
}
