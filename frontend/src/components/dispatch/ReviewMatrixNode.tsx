import React, { memo, useState } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import type { ReviewTile } from '../../types';

export interface ReviewMatrixNodeData extends Record<string, unknown> {
  tiles: ReviewTile[];
  onPassTile?: (tileId: string) => void;
  onReworkTile?: (tileId: string) => void;
}

const TOTAL_SLOTS = 100; // 10 cols x 10 rows borderless micro-matrix

const ReviewMatrixNodeComponent: React.FC<NodeProps> = ({ data }) => {
  const { tiles, onPassTile, onReworkTile } = data as ReviewMatrixNodeData;
  const [hoveredTile, setHoveredTile] = useState<ReviewTile | null>(null);
  const [selectedTileId, setSelectedTileId] = useState<string | null>(null);

  const slotMap = new Map<number, ReviewTile>();
  for (const t of tiles) {
    slotMap.set(t.slotIndex, t);
  }

  const selectedTile = tiles.find((t) => t.id === selectedTileId) || null;
  const activeTile = selectedTile || hoveredTile;
  const draftCount = tiles.filter((t) => t.reviewStage === 'draft').length;
  const finalCount = tiles.length - draftCount;

  return (
    <div
      className="nodrag nopan pointer-events-auto relative flex flex-col items-center select-none"
      onPointerDown={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      {/* Subtle floating title */}
      <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-500">
        <span>待审池</span>
        <span className="font-mono font-bold text-slate-700">{tiles.length}</span>
        {tiles.length > 0 && (
          <span className="rounded-full bg-white/80 px-1.5 py-[0.5px] text-[9px] font-bold text-slate-500 shadow-2xs">
            {draftCount > 0 && finalCount > 0
              ? `初审${draftCount} · 终审${finalCount}`
              : draftCount > 0
                ? `底稿初审 ${draftCount}`
                : `成片终审 ${finalCount}`}
          </span>
        )}
      </div>

      {/* Subtle Frosted Inset Ceramic 10 x 10 Micro-Square Matrix */}
      <div
        className="relative rounded-[18px] p-2.5"
        onMouseLeave={() => setHoveredTile(null)}
        style={{
          background: 'rgba(255, 255, 255, 0.52)',
          boxShadow:
            'inset 2px 2px 6px rgba(180, 196, 218, 0.42), inset -2px -2px 6px rgba(255, 255, 255, 0.88)',
        }}
      >
        {/* Unified Left Intake Handle */}
        <Handle
          type="target"
          position={Position.Left}
          id="in"
          style={{ top: '50%', left: -3 }}
        />
        {/* Unified Right Standby Output Handle (used when no active tiles are lit) */}
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          style={{ top: '50%', right: -3 }}
        />

        <div className="grid grid-cols-10 gap-[4px]">
          {Array.from({ length: TOTAL_SLOTS }).map((_, slotIdx) => {
            const tile = slotMap.get(slotIdx);
            if (!tile) {
              return (
                <div
                  key={slotIdx}
                  className="h-[9px] w-[9px] rounded-[2.5px] bg-[#DCE4F0]/80 transition-colors"
                />
              );
            }

            const isReviewing = tile.status === 'reviewing';
            const isRework = tile.status === 'rework';
            const isDraft = tile.reviewStage === 'draft';
            const isSelected = selectedTileId === tile.id;
            const tileBg = isRework
              ? '#EF4444'
              : isDraft
                ? `${tile.color}38`
                : tile.color;

            return (
              <div
                key={slotIdx}
                className="relative flex h-[9px] w-[9px] items-center justify-center"
                onMouseEnter={() => setHoveredTile(tile)}
                onMouseLeave={() => setHoveredTile(null)}
              >
                {/* Exact per-tile Source Handle when reviewing or reworking */}
                {(isReviewing || isRework) && (
                  <Handle
                    type="source"
                    position={Position.Right}
                    id={`tile-${tile.id}`}
                    style={{ top: '50%', right: -2 }}
                  />
                )}

                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedTileId((prev) => (prev === tile.id ? null : tile.id));
                  }}
                  style={{
                    backgroundColor: tileBg,
                    border: isDraft && !isRework ? `1.5px solid ${tile.color}` : undefined,
                    boxShadow: isRework
                      ? '0 0 0 1.5px #FFFFFF, 0 0 8px #EF4444'
                      : isReviewing
                        ? `0 0 0 1.2px #FFFFFF, 0 0 6px ${tile.color}99`
                        : `0 1px 4px ${tile.color}66`,
                  }}
                  className={`h-full w-full cursor-pointer rounded-[3px] transition-transform duration-150 hover:scale-125 ${
                    isRework ? 'animate-pulse ring-1 ring-rose-500' : ''
                  } ${isSelected ? 'scale-125 ring-1 ring-slate-900' : ''}`}
                />
              </div>
            );
          })}
        </div>
      </div>

      {/* Minimal Floating Tooltip Pill — strictly position:absolute so hover NEVER alters node dimensions or flickers */}
      {activeTile && (
        <div
          className={`absolute top-full left-1/2 z-30 mt-2 -translate-x-1/2 ${
            selectedTile ? 'pointer-events-auto' : 'pointer-events-none'
          }`}
        >
          <div className="neu-soft flex items-center gap-1.5 whitespace-nowrap rounded-full px-3 py-1 text-[10px]">
            <span
              className="h-2 w-2 shrink-0 rounded-[2px]"
              style={{
                backgroundColor: activeTile.status === 'rework' ? '#EF4444' : activeTile.color,
              }}
            />
            <span
              className={`shrink-0 rounded-full px-1.5 py-[0.5px] text-[8.5px] font-bold ${
                activeTile.status === 'rework'
                  ? 'bg-rose-100 text-rose-600'
                  : activeTile.reviewStage === 'draft'
                    ? 'bg-sky-100 text-sky-700'
                    : 'bg-violet-100 text-violet-700'
              }`}
            >
              {activeTile.status === 'rework'
                ? '返工中'
                : activeTile.reviewStage === 'draft'
                  ? '底稿初审'
                  : '成片终审'}
            </span>
            <span className="max-w-[160px] truncate font-bold text-slate-800">
              {activeTile.drama} {activeTile.ep}
            </span>
            <span className="text-slate-400">{activeTile.producerId}号</span>
            {selectedTile && (
              <>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onPassTile?.(selectedTile.id);
                    setSelectedTileId(null);
                  }}
                  className="cursor-pointer rounded-full bg-emerald-500 px-2 py-[1px] text-[9px] font-bold text-white"
                >
                  通过
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onReworkTile?.(selectedTile.id);
                  }}
                  className="cursor-pointer rounded-full bg-rose-500 px-2 py-[1px] text-[9px] font-bold text-white"
                >
                  返工
                </button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

export const ReviewMatrixNode = memo(ReviewMatrixNodeComponent);
