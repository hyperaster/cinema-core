import { useEffect, useState } from 'react';
import { posterProxyUrl } from '../../api/client';
import type { MediaItem } from '../../api/types';

interface MediaCardProps {
  item: MediaItem;
  subscribed?: boolean;
  onSelect: (item: MediaItem) => void;
}

const KIND_LABEL: Record<string, string> = {
  tv: 'TV',
  movie: '剧场版',
  ova: 'OVA',
};

export function MediaCard({ item, subscribed = false, onSelect }: MediaCardProps) {
  const [imgErr, setImgErr] = useState(false);
  useEffect(() => {
    setImgErr(false);
  }, [item.poster_url]);
  const src = !imgErr && item.poster_url ? posterProxyUrl(item.poster_url, true) : '';

  return (
    <button
      type="button"
      onClick={() => onSelect(item)}
      className="ef-chamfer-card ef-pressable group text-left flex flex-col bg-[var(--surface)] border border-[var(--border)] hover:border-[var(--accent-ui)] hover:-translate-y-0.5 transition-all cursor-pointer overflow-hidden min-w-0"
    >
      <div className="relative w-full aspect-[2/3] bg-[var(--surface-2)] overflow-hidden border-b border-[var(--border)]">
        {src ? (
          <img
            src={src}
            alt={item.title}
            loading="lazy"
            onError={() => setImgErr(true)}
            className="w-full h-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
          />
        ) : (
          <div className="w-full h-full flex flex-col items-center justify-center gap-1.5 px-3 text-center bg-[var(--surface-2)]">
            <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="text-[var(--text-3)]">
              <rect x="2" y="4" width="20" height="16" />
              <polygon points="10,9 15,12 10,15" fill="currentColor" stroke="none" />
            </svg>
            <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)] uppercase truncate max-w-full">
              {item.year || 'NO POSTER'}
            </span>
          </div>
        )}

        <div className="absolute top-1.5 left-1.5 flex items-center gap-1">
          {item.anime_kind && KIND_LABEL[item.anime_kind] && (
            <span className="ef-mono text-[10px] font-extrabold px-1.5 py-0.5 bg-[var(--panel-head-bg)] text-[var(--panel-head-fg)] border border-[var(--border-strong)]">
              {KIND_LABEL[item.anime_kind]}
            </span>
          )}
          {item.year && (
            <span className="ef-mono text-[10px] font-bold px-1.5 py-0.5 bg-black/75 text-white">
              {item.year}
            </span>
          )}
        </div>

        {subscribed && (
          <span className="ef-mono text-[10px] font-extrabold px-1.5 py-0.5 bg-[var(--ok)] text-[#181a1f] absolute top-1.5 right-1.5">
            {item.media_type === 'anime' ? '已追番' : '已订阅'}
          </span>
        )}

        {item.rating > 0 && (
          <span className="ef-mono text-[10.5px] font-extrabold px-1.5 py-0.5 bg-[var(--accent-ui)] text-[var(--accent-ui-ink)] absolute bottom-1.5 right-1.5">
            {item.rating.toFixed(1)}
          </span>
        )}
      </div>

      <div className="p-2.5 flex flex-col gap-1 min-w-0 flex-1">
        <div className="text-[13px] font-extrabold text-[var(--text)] leading-snug line-clamp-2 break-words">
          {item.title}
        </div>
        {item.original_title && item.original_title !== item.title && (
          <div className="text-[11px] text-[var(--text-3)] truncate">{item.original_title}</div>
        )}
      </div>
    </button>
  );
}
