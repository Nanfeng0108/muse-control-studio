import React, { memo } from 'react';
import { BaseEdge, Position, getBezierPath, type EdgeProps } from '@xyflow/react';

export interface SilkEdgeData extends Record<string, unknown> {
  color: string;
  active: boolean;
  subtle?: boolean;
  pulse?: boolean;
  rework?: boolean;
  durationSec?: number;
  strokeWidth?: number;
  strokeOpacity?: number;
  curvature?: number;
  laneOffset?: number;
}

const OrganicSilkEdgeComponent: React.FC<EdgeProps> = ({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
}) => {
  const edgeData = (data || {}) as SilkEdgeData;
  const color = edgeData.color || '#CBD5E1';
  const active = Boolean(edgeData.active);
  const subtle = Boolean(edgeData.subtle);
  const pulse = Boolean(edgeData.pulse);
  const rework = Boolean(edgeData.rework);
  const durationSec = rework ? 0.85 : (edgeData.durationSec ?? 3.0);
  const k = edgeData.curvature ?? 0.42;
  const laneOffset = edgeData.laneOffset ?? 0;

  let edgePath: string;
  if (
    sourcePosition === Position.Right &&
    targetPosition === Position.Left &&
    targetX > sourceX
  ) {
    const dx = targetX - sourceX;
    const c1x = sourceX + dx * k;
    const c2x = targetX - dx * k;
    edgePath = `M ${sourceX} ${sourceY} C ${c1x} ${sourceY + laneOffset}, ${c2x} ${targetY + laneOffset}, ${targetX} ${targetY}`;
  } else {
    [edgePath] = getBezierPath({
      sourceX,
      sourceY,
      sourcePosition,
      targetX,
      targetY,
      targetPosition,
      curvature: k,
    });
  }

  const strokeWidth =
    edgeData.strokeWidth ?? (rework ? 2.3 : active ? (subtle ? 1.35 : 1.55) : 1.1);
  const strokeOpacity =
    edgeData.strokeOpacity ?? (rework ? 0.92 : active ? (subtle ? 0.48 : 0.68) : subtle ? 0.28 : 0.42);

  return (
    <g>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke: color,
          strokeWidth,
          strokeOpacity,
          strokeLinecap: 'round',
        }}
      />

      {/* Glowing Animated Pulse Bead (2 high-speed beads when rework === true!) */}
      {active && pulse && (
        <g>
          <circle r={rework ? 5.2 : 4.0} fill={color} opacity={rework ? 0.36 : 0.24}>
            <animateMotion
              dur={`${durationSec}s`}
              repeatCount="indefinite"
              path={edgePath}
            />
          </circle>
          <circle r={rework ? 3.0 : 2.3} fill={color} stroke="#FFFFFF" strokeWidth={1.1}>
            <animateMotion
              dur={`${durationSec}s`}
              repeatCount="indefinite"
              path={edgePath}
            />
          </circle>
          {rework && (
            <circle r={2.8} fill="#EF4444" stroke="#FFFFFF" strokeWidth={1.2}>
              <animateMotion
                dur={`${durationSec}s`}
                begin={`${(durationSec / 2).toFixed(2)}s`}
                repeatCount="indefinite"
                path={edgePath}
              />
            </circle>
          )}
        </g>
      )}
    </g>
  );
};

export const OrganicSilkEdge = memo(OrganicSilkEdgeComponent);
