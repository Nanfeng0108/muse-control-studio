import React, { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';

const DeliveryAnchorNodeComponent: React.FC<NodeProps> = () => {
  return (
    <div className="relative h-4 w-4">
      <Handle
        type="target"
        position={Position.Left}
        id="in"
        style={{ top: '50%', left: 0 }}
      />
      <span className="pointer-events-none absolute left-[-4px] top-1/2 h-[8px] w-[8px] -translate-y-1/2 rounded-full border-[1.5px] border-white bg-rose-500 shadow-[0_0_8px_rgba(239,68,68,0.5)]" />
    </div>
  );
};

export const DeliveryAnchorNode = memo(DeliveryAnchorNodeComponent);
