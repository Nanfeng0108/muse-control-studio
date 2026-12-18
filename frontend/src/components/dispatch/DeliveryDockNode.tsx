import React, { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import type { DeliveryFeedItem } from '../../types';
import { DeliveryDock } from './DeliveryDock';

export interface DeliveryDockNodeData extends Record<string, unknown> {
  feed: DeliveryFeedItem[];
  quotaDone: number;
  quotaTotal: number;
  rawPoolCount: number;
  finishedCount: number;
  blockedCount: number;
  onOpenWorkspace: () => void;
  onSelectFeedItem?: (item: DeliveryFeedItem) => void;
}

const DeliveryDockNodeComponent: React.FC<NodeProps> = ({ data }) => {
  const d = data as DeliveryDockNodeData;

  return (
    <div
      className="nodrag nopan nowheel pointer-events-auto relative"
      onPointerDown={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      {/* Unified Coral Handle locked pixel-exact to DeliveryDock's left center border */}
      <Handle
        type="target"
        position={Position.Left}
        id="in"
        style={{ top: '50%', left: -1 }}
      />
      <DeliveryDock
        feed={d.feed}
        quotaDone={d.quotaDone}
        quotaTotal={d.quotaTotal}
        rawPoolCount={d.rawPoolCount}
        finishedCount={d.finishedCount}
        blockedCount={d.blockedCount}
        onOpenWorkspace={d.onOpenWorkspace}
        onSelectFeedItem={d.onSelectFeedItem}
      />
    </div>
  );
};

export const DeliveryDockNode = memo(DeliveryDockNodeComponent);
