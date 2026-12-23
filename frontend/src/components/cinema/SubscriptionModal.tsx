import { useEffect, useState } from 'react';
import { cinemaApi } from '../../api/client';
import type {
  MediaType,
  SubscriptionItem,
  SubscriptionPayload,
  SubscriptionStatus,
} from '../../api/types';
import { Button, Field, Modal, OptionGroup, PrefRow, Switch, useToast } from '../endfield';

interface SubscriptionModalProps {
  open: boolean;
  mediaType: MediaType;
  editing: SubscriptionItem | null;
  onClose: () => void;
  onSaved: () => void;
}

export function SubscriptionModal({
  open,
  mediaType,
  editing,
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
  const [season, setSeason] = useState(1);
  const [totalEpisodes, setTotalEpisodes] = useState(0);
  const [currentEpisode, setCurrentEpisode] = useState(0);
  const [status, setStatus] = useState<SubscriptionStatus>('ongoing');
  const [enabled, setEnabled] = useState(true);
  const [subgroup, setSubgroup] = useState('');
  const [rssUrl, setRssUrl] = useState('');
  const [includeText, setIncludeText] = useState('');
  const [excludeText, setExcludeText] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open || !editing) return;
    setTitle(editing.title);
    setOriginalTitle(editing.original_title);
    setYear(editing.year);
    setPosterUrl(editing.poster_url);
    setTmdbId(editing.tmdb_id);
    setBgmId(editing.bgm_id);
    setSeason(editing.season || 1);
    setTotalEpisodes(editing.total_episodes || 0);
    setCurrentEpisode(editing.current_episode || 0);
    setStatus(editing.status);
    setEnabled(editing.enabled);
    setSubgroup(editing.subgroup || '');
    setRssUrl(editing.rss_url || '');
    setIncludeText((editing.include_rules || []).join(', '));
    setExcludeText((editing.exclude_rules || []).join(', '));
  }, [open, editing]);

  const handleSave = async () => {
    if (!editing) return;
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
        anime_kind: editing.anime_kind || '',
        tmdb_id: tmdbId.trim(),
        bgm_id: bgmId.trim(),
        title: title.trim(),
        original_title: (originalTitle || title).trim(),
        year: year.trim(),
        poster_url: posterUrl.trim(),
        season: mediaType === 'movie' ? 0 : Math.max(0, Number(season) || 1),
        total_episodes: mediaType === 'movie' ? 1 : Math.max(0, Number(totalEpisodes) || 0),
        current_episode: Math.max(0, Number(currentEpisode) || 0),
        status,
        enabled,
        subgroup: subgroup.trim(),
        rss_url: rssUrl.trim(),
        include_rules: splitRules(includeText),
        exclude_rules: splitRules(excludeText),
      };

      await cinemaApi.updateSubscription(editing.id, payload);
      toast('订阅配置已更新');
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
      title="EDIT // 编辑订阅规则"
      kicker="SUBSCRIPTION CONFIGURATION"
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
          {mediaType !== 'movie' && (
            <>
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
            </>
          )}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="flex flex-col gap-1.5">
            <span className="text-[12.5px] font-bold text-[var(--text)]">STATUS // 订阅状态</span>
            <OptionGroup
              options={[
                { value: 'ongoing', label: '追踪中' },
                { value: 'completed', label: '已完结' },
                { value: 'paused', label: '已暂停' },
              ]}
              value={status}
              onChange={v => setStatus(v as SubscriptionStatus)}
            />
          </div>

          <PrefRow
            title="自动轮询检查"
            desc={
              <>
                <div>开启：后台定时巡检并在发现新资源时自动推送下载。</div>
                <div>关闭：仅保留订阅记录不自动抓取。</div>
              </>
            }
            control={<Switch checked={enabled} onCheckedChange={setEnabled} />}
          />
        </div>

        {mediaType !== 'movie' && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field
              label="SUBGROUP // 限定字幕组"
              value={subgroup}
              onChange={e => setSubgroup(e.target.value)}
              hint="仅追踪该字幕组发布的更新，留空则不限定。"
            />
            <Field
              label="DEDICATED RSS // 专属 RSS 订阅地址（可选）"
              value={rssUrl}
              onChange={e => setRssUrl(e.target.value)}
              hint="填写后优先直接轮询该专属 RSS 源。"
            />
          </div>
        )}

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
