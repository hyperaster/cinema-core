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

function splitRuleInput(raw: string): string[] {
  const out: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    let buf = '';
    let escaped = false;
    let paren = 0;
    let bracket = 0;
    let brace = 0;
    const flush = () => {
      const value = buf.trim();
      if (value && !out.includes(value)) out.push(value);
      buf = '';
    };
    for (const ch of line) {
      if (escaped) {
        buf += ch;
        escaped = false;
        continue;
      }
      if (ch === '\\') {
        buf += ch;
        escaped = true;
        continue;
      }
      if (ch === '[') bracket += 1;
      else if (ch === ']' && bracket > 0) bracket -= 1;
      else if (ch === '(') paren += 1;
      else if (ch === ')' && paren > 0) paren -= 1;
      else if (ch === '{') brace += 1;
      else if (ch === '}' && brace > 0) brace -= 1;
      if ((ch === ',' || ch === '，') && paren === 0 && bracket === 0 && brace === 0) {
        flush();
        continue;
      }
      buf += ch;
    }
    flush();
  }
  return out;
}

function splitRulesForSave(raw: string, existing: string[] | undefined): string[] {
  const baseline = (existing || []).join('\n');
  return raw === baseline ? [...(existing || [])] : splitRuleInput(raw);
}

function parseNonNegativeInt(value: number): number | null {
  if (!Number.isFinite(value) || !Number.isInteger(value) || value < 0) {
    return null;
  }
  return value;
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
    setSeason(editing.season ?? (mediaType === 'movie' ? 0 : 1));
    setTotalEpisodes(editing.total_episodes || 0);
    setCurrentEpisode(editing.current_episode || 0);
    setStatus(editing.status);
    setEnabled(editing.enabled);
    setSubgroup(editing.subgroup || '');
    setRssUrl(editing.rss_url || '');
    setIncludeText((editing.include_rules || []).join('\n'));
    setExcludeText((editing.exclude_rules || []).join('\n'));
  }, [open, editing, mediaType]);

  const handleSave = async () => {
    if (!editing) return;
    if (!title.trim()) {
      toast('请填写作品标题');
      return;
    }
    const nextSeason = mediaType === 'movie' ? 0 : parseNonNegativeInt(season);
    const nextTotal = mediaType === 'movie' ? 1 : parseNonNegativeInt(totalEpisodes);
    const nextCurrent = parseNonNegativeInt(currentEpisode);
    if (nextSeason === null) {
      toast('所属季号必须为非负整数');
      return;
    }
    if (nextTotal === null) {
      toast('作品总集数必须为非负整数');
      return;
    }
    if (nextCurrent === null) {
      toast('已收集数必须为非负整数');
      return;
    }
    if (mediaType !== 'movie' && nextTotal > 0 && nextCurrent > nextTotal) {
      toast('已收集数不能大于作品总集数');
      return;
    }
    const nextRssUrl = rssUrl.trim();
    if (mediaType !== 'movie' && nextRssUrl && !/^https?:\/\//i.test(nextRssUrl)) {
      toast('专属订阅地址必须以 http:// 或 https:// 开头');
      return;
    }
    setSaving(true);
    try {
      const payload: SubscriptionPayload = {
        media_type: mediaType,
        anime_kind: editing.anime_kind || '',
        tmdb_id: tmdbId.trim(),
        bgm_id: bgmId.trim(),
        title: title.trim(),
        original_title: originalTitle.trim() || title.trim(),
        year: year.trim(),
        poster_url: posterUrl.trim(),
        season: nextSeason,
        total_episodes: nextTotal,
        current_episode: nextCurrent,
        status,
        enabled,
        subgroup: subgroup.trim(),
        rss_url: nextRssUrl,
        include_rules: splitRulesForSave(includeText, editing.include_rules),
        exclude_rules: splitRulesForSave(excludeText, editing.exclude_rules),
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
        <div className="w-full flex items-center justify-end gap-2 flex-wrap">
          <Button size="md" variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button size="md" variant="accent" disabled={saving} onClick={() => void handleSave()}>
            {saving ? '保存中...' : 'APPLY // 保存'}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-3.5">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field
            label="作品中文标题"
            value={title}
            onChange={e => setTitle(e.target.value)}
            required
          />
          <Field
            label="作品原始片名"
            value={originalTitle}
            onChange={e => setOriginalTitle(e.target.value)}
            hint="用于命名模板路径渲染。"
          />
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <Field label="发行年份" value={year} onChange={e => setYear(e.target.value)} />
          {mediaType !== 'movie' && (
            <>
              <Field
                label="所属季号"
                type="number"
                min={0}
                value={season}
                onChange={e => setSeason(Number(e.target.value) || 0)}
              />
              <Field
                label="已收集数"
                type="number"
                min={0}
                value={currentEpisode}
                onChange={e => setCurrentEpisode(Number(e.target.value) || 0)}
              />
              <Field
                label="作品总集数"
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
            <span className="text-[12.5px] font-bold text-[var(--text)]">订阅状态</span>
            <OptionGroup
              options={[
                { value: 'ongoing', label: '订阅中' },
                { value: 'completed', label: '已完结' },
                { value: 'paused', label: '已停更' },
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
              label="限定字幕组"
              optional
              value={subgroup}
              onChange={e => setSubgroup(e.target.value)}
              hint="仅追踪该字幕组发布的更新，留空则不限定。"
            />
            <Field
              label="专属订阅地址"
              optional
              value={rssUrl}
              onChange={e => setRssUrl(e.target.value)}
              hint="填写后优先直接轮询该专属 RSS 源。"
            />
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <RuleField
            label="必须命中规则"
            value={includeText}
            onChange={setIncludeText}
            hint="每行一条，支持正则与关键词；同行可用英文逗号分隔。需全部命中。"
          />
          <RuleField
            label="排除匹配规则"
            value={excludeText}
            onChange={setExcludeText}
            hint="每行一条，支持正则与关键词；同行可用英文逗号分隔。命中任意一项即跳过。"
          />
        </div>
      </div>
    </Modal>
  );
}

function RuleField({
  label,
  value,
  onChange,
  hint,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint: string;
}) {
  return (
    <div className="flex flex-col gap-1.5 min-w-0">
      <label className="text-[12.5px] font-bold text-[var(--text)] flex items-center gap-2 flex-wrap">
        <span>{label}</span>
        <span className="px-1.5 py-[2px] ef-mono text-[9.5px] leading-none font-bold bg-[var(--surface-3)] text-[var(--text-3)] border border-[var(--border-strong)]">
          可选
        </span>
      </label>
      <textarea
        rows={3}
        value={value}
        onChange={e => onChange(e.target.value)}
        spellCheck={false}
        className="ef-mono w-full min-w-0 p-2.5 border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--text)] text-[12px] leading-relaxed outline-none transition-colors focus:border-[var(--accent-ui)] focus:bg-[var(--surface)] resize-y"
      />
      <div className="text-[11.5px] text-[var(--text-2)] leading-snug">{hint}</div>
    </div>
  );
}
