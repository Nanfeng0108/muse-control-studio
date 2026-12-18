import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react';
import type { AgentMessage, DeliveryFeedItem, MuseAgent, ReviewTile } from '../../types';
import { MuseFlowNode, type MuseNodeData } from './MuseFlowNode';
import { DeliveryDockNode, type DeliveryDockNodeData } from './DeliveryDockNode';
import { ReviewMatrixNode, type ReviewMatrixNodeData } from './ReviewMatrixNode';
import { OrganicSilkEdge, type SilkEdgeData } from './OrganicSilkEdge';
import { NodeInspectorPopover } from './NodeInspectorPopover';
import { MasterChatDrawer } from './MasterChatDrawer';

interface DispatchCanvasProps {
  agents: MuseAgent[];
  adminName?: string;
  feed: DeliveryFeedItem[];
  messages: AgentMessage[];
  reviewTiles: ReviewTile[];
  queueWaitingCount: number;
  quotaDone: number;
  quotaTotal: number;
  rawPoolCount: number;
  finishedCount: number;
  onOpenWorkspace: () => void;
  onOpenCommsForAgent: (agentId: string) => void;
  onSendToMaster: (content: string) => void;
  onMarkAuthorized: (agentId: string) => void;
  onReassignTask: (agentId: string) => void;
  onPassTile: (tileId?: string) => void;
  onReworkTile: (tileId?: string) => void;
  onOpenOnboard?: () => void;
}

const nodeTypes = {
  muse: MuseFlowNode,
  reviewMatrix: ReviewMatrixNode,
  deliveryDock: DeliveryDockNode,
};

const edgeTypes = {
  silk: OrganicSilkEdge,
};

const DispatchCanvasInner: React.FC<DispatchCanvasProps> = ({
  agents,
  adminName = 'Admin',
  feed,
  messages,
  reviewTiles,
  queueWaitingCount,
  quotaDone,
  quotaTotal,
  rawPoolCount,
  finishedCount,
  onOpenWorkspace,
  onOpenCommsForAgent,
  onSendToMaster,
  onMarkAuthorized,
  onReassignTask,
  onPassTile,
  onReworkTile,
  onOpenOnboard,
}) => {
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);
  const [masterChatOpen, setMasterChatOpen] = useState(false);
  const [filterMode, setFilterMode] = useState<'all' | 'online'>('all');
  const { fitView } = useReactFlow();
  const hasMountedRef = useRef(false);

  const masterAgent = useMemo(
    () => agents.find((a) => a.column === 'master') || null,
    [agents]
  );

  const handleSelectAgent = (a: MuseAgent) => {
    if (a.column === 'master') {
      setSelectedAgentId(null);
      setMasterChatOpen((prev) => !prev);
    } else {
      setMasterChatOpen(false);
      setSelectedAgentId((prev) => (prev === a.id ? null : a.id));
    }
  };

  const visibleAgents = useMemo(() => {
    if (filterMode === 'all') return agents;
    return agents.filter((a) => a.column === 'master' || (!a.disabled && a.health?.pollOk));
  }, [agents, filterMode]);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.id === selectedAgentId) || null,
    [agents, selectedAgentId]
  );

  const { nodes, edges } = useMemo(() => {
    const flowNodes: Node[] = [];
    const flowEdges: Edge[] = [];

    const sortById = (a: MuseAgent, b: MuseAgent) => {
      const na = Number(a.id);
      const nb = Number(b.id);
      if (Number.isFinite(na) && Number.isFinite(nb) && na !== nb) return na - nb;
      return a.id.localeCompare(b.id);
    };

    const master = visibleAgents.find((a) => a.column === 'master');
    const reviewers = visibleAgents.filter((a) => a.column === 'review').sort(sortById);
    const rawExec = visibleAgents.filter((a) => a.column !== 'master' && a.column !== 'review');
    // Supply nodes cleanly at the top of the arc, followed by editors sorted numerically (02 -> 13)
    const supplyNodes = rawExec.filter((a) => a.roleLabel === '供料').sort(sortById);
    const editorNodes = rawExec.filter((a) => a.roleLabel !== '供料').sort(sortById);
    const arcExecNodes = [...supplyNodes, ...editorNodes];

    const ARC_SPECTRUM = [
      '#3B82F6', // sapphire
      '#6366F1', // iris indigo
      '#0EA5E9', // sky azure
      '#10B981', // jade emerald
      '#EC4899', // sakura rose
      '#F97316', // warm amber-orange
      '#06B6D4', // aqua cyan
      '#8B5CF6', // soft violet
      '#3B82F6', // cobalt
      '#6366F1', // periwinkle
    ];

    const centerY = 340;

    if (master) {
      flowNodes.push({
        id: master.id,
        type: 'muse',
        position: { x: 24, y: centerY - 62 },
        data: {
          agent: master,
          selected: masterChatOpen,
          onSelectAgent: handleSelectAgent,
        } as MuseNodeData,
      });
    }

    // Graceful Single Crescent Arc Fan — golden horizontal sweep (dx > dy), ZERO crossing wires!
    const count = arcExecNodes.length;
    const useArcCompact = count >= 2;
    const rowPitch =
      count <= 1
        ? 0
        : count <= 5
          ? 64
          : count <= 8
            ? 50
            : Math.max(36, Math.min(44, Math.floor(410 / (count - 1))));
    const spanHeight = count <= 1 ? 0 : (count - 1) * rowPitch;
    const topCenterY = centerY - spanHeight / 2;
    const arcBaseX = 336;
    const arcBulge = count >= 4 ? 52 : 20;

    let editorColorIdx = 0;
    const arcColorById = new Map<string, string>();

    arcExecNodes.forEach((a, idx) => {
      const isOnline = !a.disabled && a.health?.pollOk;
      const isSupply = a.roleLabel === '供料';
      const isAlert = a.state === 'auth_blocked';
      const spectrumColor = isSupply
        ? '#F59E0B'
        : ARC_SPECTRUM[editorColorIdx++ % ARC_SPECTRUM.length];
      const displayColor = isAlert ? '#EF4444' : isOnline ? spectrumColor : '#CBD5E1';
      arcColorById.set(a.id, displayColor);

      const t = count <= 1 ? 0.5 : idx / (count - 1);
      const x = Math.round(arcBaseX + Math.sin(t * Math.PI) * arcBulge);
      const y = Math.round(topCenterY + t * spanHeight - (useArcCompact ? 17 : 24));
      flowNodes.push({
        id: a.id,
        type: 'muse',
        position: { x, y },
        data: {
          agent: a,
          selected: selectedAgentId === a.id,
          arcCompact: useArcCompact,
          displayColor,
          onSelectAgent: handleSelectAgent,
        } as MuseNodeData,
      });
    });

    // 2.5) Frosted Inset Ceramic 10x10 Review Matrix — optically locked to centerY
    const matrixX = 716;
    flowNodes.push({
      id: 'review-matrix',
      type: 'reviewMatrix',
      position: { x: matrixX, y: centerY - 95 },
      selectable: false,
      draggable: false,
      data: {
        tiles: reviewTiles,
        onPassTile: (tid) => onPassTile(tid),
        onReworkTile: (tid) => onReworkTile(tid),
      } as ReviewMatrixNodeData,
    });

    // Reviewers column — razor-exact mirror symmetry around centerY (accounting for top label height)
    const revX = 960;
    const revSpan =
      reviewers.length <= 1
        ? 0
        : reviewers.length === 2
          ? 184
          : Math.min(340, (reviewers.length - 1) * 126);
    const revStartCenterY = centerY - revSpan / 2;
    reviewers.forEach((r, idx) => {
      const rt = reviewers.length <= 1 ? 0.5 : idx / (reviewers.length - 1);
      const targetHandleY = revStartCenterY + rt * revSpan;
      const handleOffsetY = idx === 0 ? 51 : 29;
      flowNodes.push({
        id: r.id,
        type: 'muse',
        position: { x: revX, y: Math.round(targetHandleY - handleOffsetY) },
        data: {
          agent: r,
          selected: selectedAgentId === r.id,
          isFirstReviewer: idx === 0,
          onSelectAgent: (ag) => setSelectedAgentId((prev) => (prev === ag.id ? null : ag.id)),
        } as MuseNodeData,
      });
    });

    // Unified Delivery Center Dock (620px tall -> centerY - 310 aligns its left dot pixel-exact to centerY!)
    const dockX = 1142;
    const blockedCount = feed.filter((f) => f.category === 'blocked').length;
    flowNodes.push({
      id: 'delivery-anchor',
      type: 'deliveryDock',
      position: { x: dockX, y: centerY - 310 },
      selectable: false,
      draggable: false,
      data: {
        feed,
        quotaDone,
        quotaTotal,
        rawPoolCount,
        finishedCount,
        blockedCount,
        onOpenWorkspace,
        onSelectFeedItem: (item) => {
          if (item.fromMuseId) setSelectedAgentId(item.fromMuseId);
        },
      } as DeliveryDockNodeData,
    });

    // Edges: Master -> Single Arc Exec (non-crossing silk harp), Exec -> ReviewMatrix
    arcExecNodes.forEach((w, idx) => {
      const isOnline = !w.disabled && w.health?.pollOk;
      const isWorking = w.state === 'working';
      const strokeColor = arcColorById.get(w.id) || '#CBD5E1';

      if (master) {
        flowEdges.push({
          id: `e-${master.id}-${w.id}`,
          source: master.id,
          sourceHandle: 'out',
          target: w.id,
          targetHandle: 'in',
          type: 'silk',
          data: {
            color: strokeColor,
            active: isOnline,
            subtle: !isWorking,
            pulse: isWorking,
            strokeWidth: isWorking ? 1.85 : isOnline ? 1.3 : 1.05,
            strokeOpacity: isWorking ? 0.86 : isOnline ? 0.46 : 0.25,
            curvature: 0.43,
            durationSec: 2.8 + (idx % 4) * 0.35,
          } as SilkEdgeData,
        });
      }

      flowEdges.push({
        id: `e-${w.id}-matrix`,
        source: w.id,
        sourceHandle: 'out',
        target: 'review-matrix',
        targetHandle: 'in',
        type: 'silk',
        data: {
          color: strokeColor,
          active: isOnline,
          subtle: !isWorking,
          pulse: isWorking,
          strokeWidth: isWorking ? 1.8 : isOnline ? 1.25 : 1.0,
          strokeOpacity: isWorking ? 0.8 : isOnline ? 0.4 : 0.22,
          curvature: 0.41,
          durationSec: 2.9 + (idx % 3) * 0.35,
        } as SilkEdgeData,
      });
    });

    // Edges from SPECIFIC lit tiles (reviewing / rework) inside ReviewMatrix -> Reviewer Muse!
    // Separate same-row tiles targeting the same reviewer with smooth perpendicular laneOffset so curves never stack/overlap.
    const reviewersWithLitTile = new Set<string>();
    const activeReviewTiles = reviewTiles.filter(
      (t) => t.status === 'reviewing' || t.status === 'rework'
    );
    const sameRowBuckets = new Map<string, typeof activeReviewTiles>();
    activeReviewTiles.forEach((tile) => {
      const targetRev =
        reviewers.find((r) => r.id === tile.reviewerId) || reviewers[0];
      if (!targetRev) return;
      const row = Math.floor(tile.slotIndex / 10);
      const bucketKey = `${targetRev.id}:${row}`;
      const list = sameRowBuckets.get(bucketKey) || [];
      list.push(tile);
      sameRowBuckets.set(bucketKey, list);
    });
    sameRowBuckets.forEach((list) => list.sort((a, b) => a.slotIndex - b.slotIndex));

    activeReviewTiles.forEach((tile) => {
      const targetRev =
        reviewers.find((r) => r.id === tile.reviewerId) || reviewers[0];
      if (!targetRev) return;
      reviewersWithLitTile.add(targetRev.id);

      const revIdx = reviewers.findIndex((r) => r.id === targetRev.id);
      const rt = reviewers.length <= 1 ? 0.5 : revIdx / (reviewers.length - 1);
      const revTargetY = revStartCenterY + rt * revSpan;
      const row = Math.floor(tile.slotIndex / 10);
      const tileY = centerY - 95 + 32 + row * 13 + 4.5;
      const bucket = sameRowBuckets.get(`${targetRev.id}:${row}`) || [tile];
      const idxInBucket = bucket.findIndex((t) => t.id === tile.id);
      const n = bucket.length;
      let laneOffset = 0;
      if (n >= 2) {
        const isNearHorizontal = Math.abs(revTargetY - tileY) < 70;
        const step = isNearHorizontal
          ? Math.min(40, Math.max(24, 72 / n))
          : Math.min(16, Math.max(10, 36 / n));
        laneOffset = (idxInBucket - (n - 1) / 2) * step;
      }

      const isRework = tile.status === 'rework';
      const isDraft = tile.reviewStage === 'draft';
      const tileColor = isRework
        ? '#EF4444'
        : arcColorById.get(tile.producerId) || tile.color;
      flowEdges.push({
        id: `e-tile-${tile.id}-${targetRev.id}`,
        source: 'review-matrix',
        sourceHandle: `tile-${tile.id}`,
        target: targetRev.id,
        targetHandle: 'in',
        type: 'silk',
        data: {
          color: tileColor,
          active: true,
          subtle: false,
          pulse: true,
          rework: isRework,
          strokeWidth: isRework ? 2.2 : isDraft ? 1.6 : 1.85,
          strokeOpacity: isRework ? 0.92 : isDraft ? 0.74 : 0.85,
          curvature: 0.45,
          laneOffset,
          durationSec: isRework ? 0.85 : isDraft ? 2.8 : 2.2,
        } as SilkEdgeData,
      });
    });

    // Graceful luminous violet guide silk from ReviewMatrix -> idle/standby Reviewers
    reviewers.forEach((r) => {
      if (reviewersWithLitTile.has(r.id)) return;
      const isOnline = !r.disabled && r.health?.pollOk;
      flowEdges.push({
        id: `e-matrix-guide-${r.id}`,
        source: 'review-matrix',
        sourceHandle: 'out',
        target: r.id,
        targetHandle: 'in',
        type: 'silk',
        data: {
          color: isOnline ? '#8B5CF6' : '#CBD5E1',
          active: isOnline,
          subtle: !isOnline,
          pulse: false,
          strokeWidth: isOnline ? 1.7 : 1.15,
          strokeOpacity: isOnline ? 0.62 : 0.32,
          curvature: 0.46,
        } as SilkEdgeData,
      });
    });

    reviewers.forEach((r, idx) => {
      const isWorking = r.state === 'working';
      const isOnline = !r.disabled && r.health?.pollOk;
      flowEdges.push({
        id: `e-${r.id}-delivery`,
        source: r.id,
        sourceHandle: 'out',
        target: 'delivery-anchor',
        targetHandle: 'in',
        type: 'silk',
        data: {
          color: isWorking || isOnline ? '#F43F5E' : '#CBD5E1',
          active: isWorking || isOnline,
          subtle: !isOnline,
          pulse: isWorking,
          strokeWidth: isOnline ? 1.75 : 1.15,
          strokeOpacity: isOnline ? 0.68 : 0.32,
          curvature: 0.46,
          durationSec: 2.6 + idx * 0.4,
        } as SilkEdgeData,
      });
    });

    return { nodes: flowNodes, edges: flowEdges };
  }, [
    visibleAgents,
    selectedAgentId,
    masterChatOpen,
    reviewTiles,
    feed,
    quotaDone,
    quotaTotal,
    rawPoolCount,
    finishedCount,
    onOpenWorkspace,
    onPassTile,
    onReworkTile,
  ]);

  const uploadingCount = agents.filter((a) => a.role === 'upload' && a.state === 'working').length;
  const alertAgents = agents.filter((a) => a.state === 'auth_blocked' || a.state === 'rebooting');
  const hasLeftPanel =
    Boolean(masterChatOpen && masterAgent) || Boolean(selectedAgent && !masterChatOpen);

  useEffect(() => {
    if (!hasMountedRef.current) {
      hasMountedRef.current = true;
      return;
    }
    const timer = window.setTimeout(() => {
      fitView({ padding: 0.05, maxZoom: 1.12, duration: 260 });
    }, 45);
    return () => window.clearTimeout(timer);
  }, [hasLeftPanel, filterMode, fitView]);

  if (agents.length === 0) {
    return (
      <div className="relative flex h-[calc(100%-80px)] w-full items-center justify-center p-8 select-none">
        <div className="neu-raised flex max-w-[440px] flex-col items-center rounded-[32px] px-10 py-11 text-center">
          <div className="neu-soft mb-5 flex h-16 w-16 items-center justify-center rounded-full p-3">
            <img src="/muse-logo.png" alt="Muse" className="h-9 w-9 object-contain" />
          </div>
          <h2 className="text-[18px] font-extrabold text-slate-900">
            尚未接入任何 Muse 节点
          </h2>
          <p className="mt-2 text-[12px] leading-relaxed text-slate-500">
            接入第一个 Muse Agent 后，调度拓扑、10×10 待审成片池与右侧交付中心将自动激活。
          </p>
          <button
            type="button"
            onClick={() => onOpenOnboard?.()}
            className="neu-coral mt-6 flex h-[42px] cursor-pointer items-center gap-2 rounded-full px-7 text-[13px] font-bold text-white transition-transform hover:scale-[1.02] active:scale-[0.98]"
          >
            + 接入首个 Muse
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="relative flex h-[calc(100%-80px)] w-full flex-col px-6 pb-5 pt-1">
      {/* Docked Side Panel + Full-Width React Flow Interactive Neural Network (ZERO overlap with Master!) */}
      <div className="relative flex min-h-0 w-full flex-1 items-stretch gap-3">
        {/* Master Direct Chat Drawer (docks cleanly on left; canvas auto-refits so 01 主脑 is never covered) */}
        {masterChatOpen && masterAgent && (
          <MasterChatDrawer
            master={masterAgent}
            messages={messages}
            adminName={adminName}
            onClose={() => setMasterChatOpen(false)}
            onSendToMaster={onSendToMaster}
          />
        )}

        {/* Ground-Truth Node Inspector (docks cleanly on left without covering Master) */}
        {selectedAgent && !masterChatOpen && (
          <NodeInspectorPopover
            agent={selectedAgent}
            messages={messages}
            onClose={() => setSelectedAgentId(null)}
            onMarkAuthorized={onMarkAuthorized}
            onReassignTask={onReassignTask}
            onOpenComms={onOpenCommsForAgent}
          />
        )}

        <div className="relative h-full min-w-0 flex-1">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            fitView
            fitViewOptions={{ padding: 0.05, maxZoom: 1.12 }}
            minZoom={0.42}
            maxZoom={1.5}
            nodesConnectable={false}
            elementsSelectable={false}
            proOptions={{ hideAttribution: true }}
            onPaneClick={() => {
              setSelectedAgentId(null);
              setMasterChatOpen(false);
            }}
          />
        </div>
      </div>

      {/* Bottom Control-Plane Pulse Bar */}
      <div className="neu-soft mx-auto mt-1 flex h-[42px] w-fit max-w-full shrink-0 items-center gap-5 whitespace-nowrap rounded-full px-5 text-[11px] font-semibold select-none">
        <div className="flex items-center gap-4">
          <span className="flex items-center gap-1.5 text-slate-600">
            <span className="h-2 w-2 shrink-0 rounded-full bg-blue-500" />
            待领队列 <strong className="text-slate-900">{queueWaitingCount}</strong>
          </span>
          <span className="flex items-center gap-1.5 text-slate-600">
            <span className="h-2 w-2 shrink-0 rounded-full bg-emerald-500" />
            分片直传 <strong className="text-slate-900">{uploadingCount}</strong>
          </span>
          <span className="hidden items-center gap-1.5 text-slate-600 lg:flex">
            <span className="h-2 w-2 shrink-0 rounded-full bg-emerald-500" />
            Drive 代理正常
          </span>
          <button
            type="button"
            onClick={() => {
              if (alertAgents[0]) setSelectedAgentId(alertAgents[0].id);
            }}
            className="flex cursor-pointer items-center gap-1.5 text-rose-600 hover:underline"
          >
            <span className="h-2 w-2 shrink-0 rounded-full bg-rose-500" />
            告警 {alertAgents.length}
          </button>
        </div>

        <span className="h-4 w-[1px] bg-slate-200" />

        <div className="flex items-center gap-2">
          {/* All / Online Filter Switch */}
          <div className="neu-inset flex h-[28px] shrink-0 items-center rounded-full p-0.5 text-[10px]">
            <button
              type="button"
              onClick={() => setFilterMode('all')}
              className={`cursor-pointer whitespace-nowrap rounded-full px-2.5 py-0.5 transition-all ${
                filterMode === 'all' ? 'neu-soft font-bold text-slate-900' : 'text-slate-500'
              }`}
            >
              全部 ({agents.length})
            </button>
            <button
              type="button"
              onClick={() => setFilterMode('online')}
              className={`cursor-pointer whitespace-nowrap rounded-full px-2.5 py-0.5 transition-all ${
                filterMode === 'online' ? 'neu-soft font-bold text-slate-900' : 'text-slate-500'
              }`}
            >
              仅在线 ({agents.filter((a) => !a.disabled && a.health?.pollOk).length})
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              setSelectedAgentId(null);
              setMasterChatOpen((prev) => !prev);
            }}
            className="neu-coral shrink-0 cursor-pointer whitespace-nowrap rounded-full px-3 py-1 text-[10px] font-bold text-white transition-transform hover:scale-[1.02]"
          >
            对话 {agents.find((a) => a.column === 'master')?.id || '当前'} 主脑
          </button>
        </div>
      </div>
    </div>
  );
};

export const DispatchCanvas: React.FC<DispatchCanvasProps> = (props) => (
  <ReactFlowProvider>
    <DispatchCanvasInner {...props} />
  </ReactFlowProvider>
);
