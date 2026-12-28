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

function getTopRightBadge(item: MediaItem, subscribed: boolean): { text: string; cls: string } | null {
  if (subscribed) {
    return { text: 'SUBBED', cls: 'bg-[#00ffa2] text-[#181a1f]' };
  }
  if (item.in_library) {
    return { text: 'IN LIB', cls: 'bg-[#00ffa2] text-[#181a1f]' };
  }
  const st = item.release_status;
  if (st === 'upcoming') {
    return {
      text: 'UPCOMING',
      cls: 'bg-[rgba(24,26,31,0.88)] text-[#cbd5e1] border border-white/25',
    };
  }
  if (st === 'theatrical') {
    return {
      text: 'THEATRICAL',
      cls: 'bg-[rgba(245,158,11,0.92)] text-[#181a1f]',
    };
  }
  if (st === 'released') {
    return {
      text: 'RELEASED',
      cls: 'bg-[rgba(16,185,129,0.9)] text-[#0f172a]',
    };
  }
  if (st === 'airing') {
    return {
      text: 'AIRING',
      cls: 'bg-[rgba(56,189,248,0.92)] text-[#0f172a]',
    };
  }
  if (st === 'ended') {
    return {
      text: 'ENDED',
      cls: 'bg-[rgba(24,26,31,0.86)] text-[#94a3b8] border border-white/20',
    };
  }
  return null;
}

export function MediaCard({ item, subscribed = false, onSelect }: MediaCardProps) {
  const [imgErr, setImgErr] = useState(false);
  useEffect(() => {
    setImgErr(false);
  }, [item.poster_url]);
  const src = !imgErr && item.poster_url ? posterProxyUrl(item.poster_url, true) : '';
  const rightBadge = getTopRightBadge(item, subscribed);
  const regionTag = (item.regions ?? []).find(Boolean) ?? '';
  const genreTags = (item.genres ?? []).filter(Boolean).slice(0, 2);

  return (
    <article
      role="button"
      tabIndex={0}
      onClick={() => onSelect(item)}
      onKeyDown={e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect(item);
        }
      }}
      className="ef-chamfer-card ef-pressable bg-[var(--surface)] border border-[var(--border)] shadow-[var(--card-shadow)] flex flex-col cursor-pointer overflow-hidden min-w-0 w-full transition-[transform,border-color] duration-150 hover:-translate-y-0.5 hover:border-[var(--accent-ui)]"
    >
      {/* Fixed 2:3 Official Poster Aspect Ratio */}
      <div className="relative w-full aspect-[2/3] bg-[var(--surface-3)] overflow-hidden border-b border-[var(--border)]">
        {src ? (
          <img
            src={src}
            alt={item.title}
            loading="lazy"
            onError={() => setImgErr(true)}
            className="w-full h-full object-cover block"
          />
        ) : (
          <div className="w-full h-full flex flex-col items-center justify-center gap-1.5 px-3 text-center bg-[var(--surface-2)]">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="text-[var(--text-3)]">
              <rect x="2" y="4" width="20" height="16" />
              <polygon points="10,9 15,12 10,15" fill="currentColor" stroke="none" />
            </svg>
            <span className="ef-mono text-[10.5px] font-bold text-[var(--text-3)] uppercase truncate max-w-full">
              {item.year || 'NO POSTER'}
            </span>
          </div>
        )}

        <div className="absolute top-[6px] left-[6px] flex items-center gap-1">
          {item.anime_kind && KIND_LABEL[item.anime_kind] && (
            <span className="ef-mono text-[10px] font-extrabold px-1.5 py-[1px] bg-[rgba(24,26,31,0.86)] text-[#f3c704] border border-[rgba(243,199,4,0.45)]">
              {KIND_LABEL[item.anime_kind]}
            </span>
          )}
          {item.year && (
            <span className="ef-mono text-[10px] font-bold px-1.5 py-[1px] bg-[rgba(16,16,16,0.84)] text-[#f3f4f6]">
              {item.year}
            </span>
          )}
        </div>

        {rightBadge && (
          <span className={`ef-mono text-[10px] font-extrabold px-1.5 py-[1px] absolute top-[6px] right-[6px] ${rightBadge.cls}`}>
            {rightBadge.text}
          </span>
        )}

        <div className="absolute bottom-[6px] left-[6px] flex items-center gap-1">
          {typeof item.eps === 'number' && item.eps > 0 && item.anime_kind !== 'movie' && (
            <span className="ef-mono text-[10px] font-bold px-1.5 py-[1px] bg-[rgba(16,16,16,0.84)] text-[#e5e7eb]">
              {item.eps} 集
            </span>
          )}
          {typeof item.rank === 'number' && item.rank > 0 && (
            <span className="ef-mono text-[10px] font-bold px-1.5 py-[1px] bg-[rgba(24,26,31,0.86)] text-[#f3c704]">
              #{item.rank}
            </span>
          )}
        </div>

        {item.rating > 0 && (
          <span className="ef-mono text-[10.5px] font-extrabold px-1.5 py-[1px] bg-[#f3c704] text-[#181a1f] absolute bottom-[6px] right-[6px]">
            {item.rating.toFixed(1)}
          </span>
        )}
      </div>

      {/* Uniform fixed-height Card Body */}
      <div className="px-2.5 py-2 h-[88px] flex flex-col justify-between gap-1 min-w-0">
        <div
          title={item.title}
          className="text-[12.5px] font-bold text-[var(--text)] leading-[1.28] line-clamp-2 break-words"
        >
          {item.title}
        </div>
        <div className="flex flex-col gap-1 min-w-0">
          <div
            title={item.original_title || item.title}
            className="text-[11px] text-[var(--text-3)] leading-[1.2] truncate"
          >
            {item.original_title && item.original_title !== item.title ? item.original_title : item.release_date || '—'}
          </div>
          <div className="flex items-center gap-1 min-w-0 h-[18px] overflow-hidden">
            {regionTag && (
              <span
                title={`地区: ${regionTag}`}
                className="px-1.5 py-[1px] text-[10px] font-bold leading-[14px] bg-[var(--surface-2)] text-[var(--text)] border border-[var(--border-strong)] shrink-0 whitespace-nowrap"
              >
                {regionTag}
              </span>
            )}
            {genreTags.map(g => (
              <span
                key={g}
                title={`类型: ${g}`}
                className="px-1.5 py-[1px] text-[10px] font-medium leading-[14px] bg-[var(--surface-3)] text-[var(--text-2)] border border-[var(--border)] whitespace-nowrap truncate"
              >
                {g}
              </span>
            ))}
            {!regionTag && genreTags.length === 0 && (
              <span className="text-[10px] text-[var(--text-3)] opacity-60 truncate">
                {item.source === 'bangumi' ? '当季放送' : '—'}
              </span>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
