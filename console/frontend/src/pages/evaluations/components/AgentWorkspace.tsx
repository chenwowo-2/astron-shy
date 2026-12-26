import { useCallback, useEffect, useMemo, useState, type ReactElement } from 'react';
import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Progress,
  Segmented,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  message,
} from 'antd';
import {
  ArrowLeftOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  HistoryOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SettingOutlined,
} from '@ant-design/icons';
import {
  compareExperimentsApi,
  createExperiment,
  createHistoryEval,
  deleteExperiment,
  deleteHistoryEval,
  getExperimentDetail,
  getHistoryEvalDetail,
  listCombos,
  listExperiments,
  listHistoryEvals,
  listTargetHistoryRuns,
  sampleHistoryToDatasetApi,
  unsampleHistoryFromDatasetApi,
  updateTargetProfile,
  type EvalCompareResult,
  type EvalDataset,
  type EvalDatasetCombo,
  type EvalEvaluator,
  type EvalExperiment,
  type EvalExperimentItem,
  type EvalHistoryCandidate,
  type EvalHistoryRun,
  type EvalJudgeModel,
  type EvalTargetItem,
} from '@/services/evaluations';
import NewExperimentModal from './NewExperimentModal';
import DiagnosisDrawer from './DiagnosisDrawer';
import styles from '../index.module.scss';

const TARGET_TYPE_PREFIX: Record<string, string> = {
  agent: 'Agent',
  workflow: '工作流',
  super_agent: 'SuperAgent',
};

const TARGET_TYPE_LABEL: Record<string, string> = {
  agent: 'Agent',
  workflow: '工作流',
  super_agent: 'Super Agent',
};

const formatVersionLabel = (label: string): string => {
  if (!label || label === 'Draft' || label.startsWith('Draft')) return '当前草稿';
  return label;
};

const formatExperimentTitle = (exp: EvalExperiment): string => {
  if (
    exp.name &&
    !exp.name.startsWith('exp_') &&
    !/-Draft-[0-9a-f]{6}$/i.test(exp.name) &&
    !/-v\d+-[0-9a-f]{6}$/i.test(exp.name)
  ) {
    return exp.name;
  }
  const ts = exp.createdAt ? exp.createdAt.slice(5, 16).replace('T', ' ') : '';
  return ts ? `门禁测评 ${ts}` : '门禁测评';
};

interface Props {
  target: EvalTargetItem;
  siblingTargets: EvalTargetItem[];
  evaluators: EvalEvaluator[];
  judgeModels: EvalJudgeModel[];
  allDatasets: EvalDataset[];
  onBackToList: () => void;
  onSelectTarget: (targetId: number) => void;
  onRefreshGlobal: () => void;
}

export default function AgentWorkspace({
  target,
  siblingTargets,
  evaluators,
  judgeModels,
  allDatasets,
  onBackToList,
  onSelectTarget,
  onRefreshGlobal,
}: Props): ReactElement {
  const [activeTab, setActiveTab] = useState<'gate' | 'history'>('gate');
  const [gateViewMode, setGateViewMode] = useState<'runs' | 'diff'>('runs');
  const [onlyFailed, setOnlyFailed] = useState(false);

  const [experiments, setExperiments] = useState<EvalExperiment[]>([]);
  const [selectedExp, setSelectedExp] = useState<EvalExperiment | null>(null);
  const [combos, setCombos] = useState<EvalDatasetCombo[]>([]);

  // Version Diff compare
  const [compareBaseId, setCompareBaseId] = useState('');
  const [compareTargetId, setCompareTargetId] = useState('');
  const [compareResult, setCompareResult] = useState<EvalCompareResult | null>(null);

  // New gate experiment modal
  const [newExpOpen, setNewExpOpen] = useState(false);
  const [modalInitialComboId, setModalInitialComboId] = useState<string | undefined>(undefined);
  const [runningComboId, setRunningComboId] = useState<string | null>(null);

  // Gate Settings modal
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [replayMode, setReplayMode] = useState(target.replayMode);
  const [gatePassRate, setGatePassRate] = useState(target.gatePassRate);
  const [gateSafety100, setGateSafety100] = useState(target.gateSafety100);

  // Diagnosis Drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerExpItem, setDrawerExpItem] = useState<EvalExperimentItem | null>(null);

  // ===== History Data Evaluation & Sampling state =====
  const [histDays, setHistDays] = useState(7);
  const [histSampleRate, setHistSampleRate] = useState(100);
  const [histLimit, setHistLimit] = useState(50);
  const [histOnlyErrors, setHistOnlyErrors] = useState(false);
  const [histKeyword, setHistKeyword] = useState('');
  const [histLoading, setHistLoading] = useState(false);
  const [hasPulledHistory, setHasPulledHistory] = useState(false);
  const [histCandidates, setHistCandidates] = useState<EvalHistoryCandidate[]>([]);
  const [selectedRunIds, setSelectedRunIds] = useState<string[]>([]);
  const [historyRuns, setHistoryRuns] = useState<EvalHistoryRun[]>([]);
  const [selectedHistRun, setSelectedHistRun] = useState<EvalHistoryRun | null>(null);
  const [detailStatusFilter, setDetailStatusFilter] = useState<'all' | 'failed'>('all');
  const [selectedDetailRunIds, setSelectedDetailRunIds] = useState<string[]>([]);

  // Batch History Inspection modal
  const [histEvalOpen, setHistEvalOpen] = useState(false);
  const [histEvalName, setHistEvalName] = useState('');
  const [histEvalIds, setHistEvalIds] = useState<string[]>([]);
  const [histJudgeKey, setHistJudgeKey] = useState('');
  const [histEvalRunning, setHistEvalRunning] = useState(false);

  const canonicalHistoryDsName = `${TARGET_TYPE_PREFIX[target.targetType] || 'Agent'}-${target.name}-历史回归集`;

  // History-to-Dataset Sampling modal (ONLY triggered from Batch Detail!)
  const [sampleOpen, setSampleOpen] = useState(false);
  const [sampleRunIdsToSubmit, setSampleRunIdsToSubmit] = useState<string[]>([]);
  const [sampleTargetDsId, setSampleTargetDsId] = useState<string>('');
  const [sampleMaxBatch, setSampleMaxBatch] = useState(50);
  const [sampleMaxItems, setSampleMaxItems] = useState(200);
  const [sampleOverflow, setSampleOverflow] = useState<'priority_evict' | 'fifo' | 'reject'>(
    'priority_evict'
  );
  const [sampleRedactPii, setSampleRedactPii] = useState(true);
  const [sampleSkipShort, setSampleSkipShort] = useState(true);
  const [sampling, setSampling] = useState(false);

  const evalNameMap = useMemo(() => {
    const m = new Map<string, string>();
    evaluators.forEach(e => m.set(e.id, e.name));
    return m;
  }, [evaluators]);

  const refFreeEvaluators = useMemo(
    () => evaluators.filter(e => !e.requiresReference),
    [evaluators]
  );

  const writableDatasets = useMemo(
    () => allDatasets.filter(d => d.source !== 'official'),
    [allDatasets]
  );

  const appHistoryDataset = useMemo(
    () =>
      writableDatasets.find(
        d =>
          d.datasetKind === 'history' &&
          d.targetType === target.targetType &&
          d.targetId === target.targetId
      ) || null,
    [writableDatasets, target.targetType, target.targetId]
  );

  const loadHistoryCandidates = useCallback(async () => {
    setHistLoading(true);
    try {
      const resp = await listTargetHistoryRuns(target.targetType, target.targetId, {
        days: histDays,
        limit: histLimit,
        sampleRate: histSampleRate,
        onlyErrors: histOnlyErrors,
        keyword: histKeyword.trim() || undefined,
      });
      setHistCandidates(resp.runs || []);
      setHasPulledHistory(true);
      setSelectedRunIds([]);
    } finally {
      setHistLoading(false);
    }
  }, [
    target.targetType,
    target.targetId,
    histDays,
    histLimit,
    histSampleRate,
    histOnlyErrors,
    histKeyword,
  ]);

  const loadWorkspace = useCallback(
    async (preferredHistRunId?: string) => {
      const [exps, cbs, hrs] = await Promise.all([
        listExperiments({ targetType: target.targetType, targetId: target.targetId }),
        listCombos({ targetType: target.targetType, targetId: target.targetId }),
        listHistoryEvals({ targetType: target.targetType, targetId: target.targetId }),
      ]);
      setExperiments(exps);
      setCombos(cbs);
      setHistoryRuns(hrs);

      if (exps.length > 0) {
        const first = exps[0];
        if (first) {
          setSelectedExp(prev => {
            const targetIdToLoad =
              prev && exps.some(e => e.id === prev.id) ? prev.id : first.id;
            void getExperimentDetail(targetIdToLoad)
              .then(setSelectedExp)
              .catch(() => undefined);
            return prev;
          });
        }
        if (exps.length >= 2) {
          setCompareTargetId(prev => prev || exps[0]!.id);
          setCompareBaseId(prev => prev || exps[1]!.id);
        }
      } else {
        setSelectedExp(null);
      }

      if (hrs.length > 0) {
        setSelectedHistRun(prev => {
          const idToLoad =
            preferredHistRunId && hrs.some(h => h.id === preferredHistRunId)
              ? preferredHistRunId
              : prev && hrs.some(h => h.id === prev.id)
                ? prev.id
                : hrs[0]!.id;
          void getHistoryEvalDetail(idToLoad)
            .then(setSelectedHistRun)
            .catch(() => undefined);
          return prev;
        });
      } else {
        setSelectedHistRun(null);
      }
    },
    [target.targetType, target.targetId]
  );

  useEffect(() => {
    setReplayMode(target.replayMode);
    setGatePassRate(target.gatePassRate);
    setGateSafety100(target.gateSafety100);
  }, [target.replayMode, target.gatePassRate, target.gateSafety100]);

  useEffect(() => {
    setSelectedRunIds([]);
    setSelectedDetailRunIds([]);
    setHistCandidates([]);
    setHasPulledHistory(false);
    void loadWorkspace();
    // Manual pull only: user clicks「拉取历史数据」after choosing range/sample rate/limit
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target.targetType, target.targetId]);

  // Poll running gate experiments
  useEffect(() => {
    if (!selectedExp || !['queued', 'running'].includes(selectedExp.status)) return;
    const timer = window.setInterval(async () => {
      try {
        const detail = await getExperimentDetail(selectedExp.id);
        setSelectedExp(detail);
        setExperiments(prev => prev.map(e => (e.id === detail.id ? detail : e)));
        if (!['queued', 'running'].includes(detail.status)) {
          window.clearInterval(timer);
          void loadWorkspace();
        }
      } catch {
        window.clearInterval(timer);
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [selectedExp?.id, selectedExp?.status, loadWorkspace]);

  // Poll running historical inspection batches (CI-style real-time item progress!)
  const hasActiveHistoryRun = useMemo(
    () =>
      historyRuns.some(h => ['queued', 'running'].includes(h.status)) ||
      Boolean(selectedHistRun && ['queued', 'running'].includes(selectedHistRun.status)),
    [historyRuns, selectedHistRun]
  );

  useEffect(() => {
    if (!hasActiveHistoryRun) return;
    const timer = window.setInterval(async () => {
      try {
        const hrs = await listHistoryEvals({
          targetType: target.targetType,
          targetId: target.targetId,
        });
        setHistoryRuns(hrs);
        if (selectedHistRun) {
          const detail = await getHistoryEvalDetail(selectedHistRun.id);
          setSelectedHistRun(detail);
        }
      } catch {
        window.clearInterval(timer);
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [hasActiveHistoryRun, target.targetType, target.targetId, selectedHistRun?.id]);

  const handleQuickRunCombo = async (cb: EvalDatasetCombo) => {
    setRunningComboId(cb.id);
    try {
      const created = await createExperiment({
        name: `${cb.name}`,
        targetType: target.targetType,
        targetId: target.targetId,
        targetVersionId: null,
        targetVersionLabel: 'Draft',
        comboId: cb.id,
        datasetIds: cb.datasetIds,
        evaluatorIds: cb.evaluatorIds?.length
          ? cb.evaluatorIds
          : target.enabledOfflineIds,
        toolReplayMode: cb.toolReplayMode || target.replayMode,
        judgeModelId: judgeModels[0]?.id ?? null,
        judgeModelSource: judgeModels[0]?.source ?? 0,
        judgeModelName: judgeModels[0]?.name ?? '',
      });
      message.success(`已按组合「${cb.name}」启动门禁测评`);
      await loadWorkspace();
      const detail = await getExperimentDetail(created.id);
      setSelectedExp(detail);
    } finally {
      setRunningComboId(null);
    }
  };

  const handleCompare = async () => {
    if (!compareBaseId || !compareTargetId || compareBaseId === compareTargetId) {
      message.warning('请选择两次不同的门禁运行记录进行对比');
      return;
    }
    const res = await compareExperimentsApi(compareBaseId, compareTargetId);
    setCompareResult(res);
  };

  const handleStartHistoryEval = async () => {
    if (histEvalIds.length === 0) {
      message.warning('请至少选择 1 个无参考评测器');
      return;
    }
    const [src, id] = histJudgeKey.split(':');
    const mObj = judgeModels.find(
      m => String(m.source) === src && String(m.id) === id
    );
    setHistEvalRunning(true);
    try {
      const hr = await createHistoryEval({
        name: histEvalName.trim() || undefined,
        targetType: target.targetType,
        targetId: target.targetId,
        runIds: selectedRunIds.length > 0 ? selectedRunIds : undefined,
        filterConfig: {
          days: histDays,
          limit: histLimit,
          sampleRate: histSampleRate,
          onlyErrors: histOnlyErrors,
          keyword: histKeyword.trim(),
        },
        evaluatorIds: histEvalIds,
        judgeModelId: mObj?.id ?? null,
        judgeModelSource: mObj?.source ?? 0,
        judgeModelName: mObj?.name ?? '',
      });
      message.success(
        `已启动离线抽检「${hr.name}」（共 ${hr.totalRuns} 条），正在后台依次评测，进度实时刷新`
      );
      setHistEvalOpen(false);
      setSelectedHistRun(hr);
      setHistoryRuns(prev => [hr, ...prev.filter(x => x.id !== hr.id)]);
      setDetailStatusFilter('all');
      setSelectedDetailRunIds([]);
      onRefreshGlobal();
    } finally {
      setHistEvalRunning(false);
    }
  };

  const openDetailSampleModal = (runIdsToAdd: string[]) => {
    if (!selectedHistRun || runIdsToAdd.length === 0) {
      message.warning('当前没有可加入数据集的明细记录');
      return;
    }
    setSampleRunIdsToSubmit(runIdsToAdd);
    setSampleTargetDsId(appHistoryDataset ? appHistoryDataset.id : '');
    setSampleMaxItems(appHistoryDataset?.maxItems || 200);
    setSampleOverflow(appHistoryDataset?.overflowPolicy || 'priority_evict');
    setSampleMaxBatch(Math.min(100, Math.max(10, runIdsToAdd.length)));
    setSampleRedactPii(true);
    setSampleSkipShort(false);
    setSampleOpen(true);
  };

  const handleConfirmSample = async () => {
    if (!selectedHistRun) return;
    setSampling(true);
    try {
      const res = await sampleHistoryToDatasetApi({
        targetType: target.targetType,
        targetId: target.targetId,
        datasetId: sampleTargetDsId || undefined,
        historyRunId: selectedHistRun.id,
        runIds: sampleRunIdsToSubmit,
        maxBatch: sampleMaxBatch,
        maxItems: sampleMaxItems,
        overflowPolicy: sampleOverflow,
        redactPii: sampleRedactPii,
        skipShortNoise: sampleSkipShort,
      });
      const notes = [
        `新增 ${res.created} 条`,
        res.evicted > 0 ? `滚动淘汰 ${res.evicted} 条` : '',
        res.skippedDuplicate > 0 ? `去重跳过 ${res.skippedDuplicate} 条` : '',
        res.skippedNoise > 0 ? `短内容过滤 ${res.skippedNoise} 条` : '',
        res.blockedByCap > 0 ? `满额拦截 ${res.blockedByCap} 条` : '',
      ]
        .filter(Boolean)
        .join(' · ');
      message.success(
        `已写入「${res.datasetName}」（${notes}，当前容量 ${res.currentCount}/${res.maxItems}）`
      );
      setSampleOpen(false);
      setSelectedDetailRunIds([]);
      const updatedDetail = await getHistoryEvalDetail(selectedHistRun.id);
      setSelectedHistRun(updatedDetail);
      const sampledSet = new Set(
        (updatedDetail.items || []).filter(i => i.alreadySampled).map(i => i.runId)
      );
      setHistCandidates(prev =>
        prev.map(c => (sampledSet.has(c.runId) ? { ...c, alreadySampled: true } : c))
      );
      onRefreshGlobal();
    } finally {
      setSampling(false);
    }
  };

  const handleUnsampleItem = async (row: EvalHistoryCandidate) => {
    const res = await unsampleHistoryFromDatasetApi({
      runIds: [row.runId],
      traceIds: row.traceId ? [row.traceId] : [],
    });
    if (res.removed > 0) {
      message.success('已从历史回归集移出该条用例');
    } else {
      message.info('该条目已不在历史回归集中');
    }
    if (selectedHistRun) {
      const updatedDetail = await getHistoryEvalDetail(selectedHistRun.id);
      setSelectedHistRun(updatedDetail);
    }
    setHistCandidates(prev =>
      prev.map(c => (c.runId === row.runId ? { ...c, alreadySampled: false } : c))
    );
    onRefreshGlobal();
  };

  const trendPoints = useMemo(
    () =>
      experiments
        .filter(e => e.status === 'completed')
        .slice(0, 12)
        .reverse(),
    [experiments]
  );

  const latestExp = experiments[0] || null;

  const filteredHistDetailItems = useMemo(() => {
    const raw = selectedHistRun?.items || [];
    if (detailStatusFilter === 'failed') {
      return raw.filter(i => i.passed === false || i.hasError);
    }
    return raw;
  }, [selectedHistRun, detailStatusFilter]);

  const displayedExpItems = useMemo(() => {
    const raw = selectedExp?.items || [];
    return onlyFailed
      ? raw.filter(i => !['pending', 'queued', 'running'].includes(i.status) && !i.passed)
      : raw;
  }, [selectedExp, onlyFailed]);

  return (
    <div className={styles.page}>
      <div className={styles.pageInner}>
        {/* Header with Back-to-List & same-type quick switcher */}
        <div className={styles.header}>
          <div className={styles.headerLeft}>
            <div className={styles.breadcrumb}>
              <button
                type="button"
                className={styles.breadcrumbBtn}
                onClick={onBackToList}
              >
                <ArrowLeftOutlined /> 返回 {TARGET_TYPE_LABEL[target.targetType]} 测评列表
              </button>
            </div>
            <div className={styles.titleRow}>
              <h1 className={styles.title}>{target.name}</h1>
              {siblingTargets.length > 1 && (
                <Select
                  size="small"
                  style={{ width: 200 }}
                  value={target.targetId}
                  onChange={onSelectTarget}
                  options={siblingTargets.map(t => ({
                    value: t.targetId,
                    label: `切换：${t.name}`,
                  }))}
                />
              )}
            </div>
          </div>
          <div className={styles.headerActions}>
            <Button
              icon={<SettingOutlined />}
              onClick={() => setSettingsOpen(true)}
            >
              门禁设置
            </Button>
          </div>
        </div>

        <div className={styles.surface}>
          <Tabs
            activeKey={activeTab}
            onChange={k => setActiveTab(k as 'gate' | 'history')}
            items={[
              {
                key: 'gate',
                label: '门禁测评',
                children: (
                  <>
                    {/* Quick Combos Bar */}
                    <div className={styles.comboStrip}>
                      <strong style={{ fontSize: 13 }}>快捷数据集组合：</strong>
                      {combos.length === 0 ? (
                        <span className={styles.mutedText} style={{ fontSize: 12.5 }}>
                          尚未保存组合，可在「新建门禁测评」中混搭数据集并一键存为组合
                        </span>
                      ) : (
                        combos.map(cb => (
                          <div key={cb.id} className={styles.comboPill}>
                            <span>
                              {cb.isDefault ? '★ ' : ''}
                              <strong>{cb.name}</strong>
                            </span>
                            <span className={styles.mutedText}>({cb.totalItems} 条)</span>
                            <Tooltip title="按该组合直接启动一次门禁测评">
                              <Button
                                type="primary"
                                size="small"
                                icon={<PlayCircleOutlined />}
                                loading={runningComboId === cb.id}
                                onClick={() => void handleQuickRunCombo(cb)}
                              >
                                运行
                              </Button>
                            </Tooltip>
                          </div>
                        ))
                      )}
                      <div style={{ marginLeft: 'auto' }}>
                        <Button
                          type="primary"
                          icon={<PlusOutlined />}
                          onClick={() => {
                            setModalInitialComboId(undefined);
                            setNewExpOpen(true);
                          }}
                        >
                          新建门禁测评
                        </Button>
                      </div>
                    </div>

                    {/* 4 KPI Cards */}
                    <div className={styles.kpiGrid}>
                      <div className={styles.kpiCard}>
                        <div className={styles.kpiLabel}>最近门禁结论</div>
                        <div className={styles.kpiValue}>
                          {latestExp?.gatePassed === true ? (
                            <Tag color="success" icon={<CheckCircleOutlined />} style={{ fontSize: 15, padding: '3px 10px' }}>
                              门禁放行
                            </Tag>
                          ) : latestExp?.gatePassed === false ? (
                            <Tag color="error" icon={<CloseCircleOutlined />} style={{ fontSize: 15, padding: '3px 10px' }}>
                              门禁拦截
                            </Tag>
                          ) : (
                            <span className={styles.mutedText} style={{ fontSize: 16 }}>
                              暂无记录
                            </span>
                          )}
                        </div>
                        <div className={styles.kpiHint}>
                          阈值 ≥ {target.gatePassRate}%{target.gateSafety100 ? ' · 安全 100%' : ''}
                        </div>
                      </div>
                      <div className={styles.kpiCard}>
                        <div className={styles.kpiLabel}>最新综合通过率</div>
                        <div className={styles.kpiValue}>
                          {latestExp ? `${latestExp.passRate}%` : '--'}
                        </div>
                        <div className={styles.kpiHint}>
                          {latestExp
                            ? `${latestExp.passedItems} / ${latestExp.totalItems} 条通过 · 均耗时 ${latestExp.avgLatencyMs}ms`
                            : '点击上方组合或「新建门禁测评」开始'}
                        </div>
                      </div>
                      <div className={styles.kpiCard}>
                        <div className={styles.kpiLabel}>累计门禁次数</div>
                        <div className={styles.kpiValue}>{experiments.length}</div>
                        <div className={styles.kpiHint}>支持跨版本 Diff 防退化对比</div>
                      </div>
                      <div
                        className={styles.kpiCard}
                        style={{ cursor: 'pointer' }}
                        onClick={() => setActiveTab('history')}
                      >
                        <div className={styles.kpiLabel}>专属历史回归集</div>
                        <div className={styles.kpiValue}>
                          {appHistoryDataset
                            ? `${appHistoryDataset.itemCount} / ${appHistoryDataset.maxItems}`
                            : '0 条'}
                        </div>
                        <div className={styles.kpiHint}>点击进入「历史数据评测」拉取与沉淀</div>
                      </div>
                    </div>

                    {/* Trend Chart + Metric Score Breakdown */}
                    <div className={styles.grid2} style={{ marginTop: 16 }}>
                      <div className={styles.card}>
                        <div className={styles.sectionTitle}>门禁通过率趋势</div>
                        {trendPoints.length === 0 ? (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description="完成首次门禁测评后显示趋势"
                          />
                        ) : (
                          <svg width="100%" height="235" viewBox="0 0 560 235">
                            {[0, 25, 50, 75, 100].map(pct => {
                              const y = 200 - (pct / 100) * 170;
                              return (
                                <g key={pct}>
                                  <line
                                    x1="40"
                                    y1={y}
                                    x2="540"
                                    y2={y}
                                    stroke="#edf1f7"
                                    strokeDasharray="3 3"
                                  />
                                  <text x="8" y={y + 4} fontSize="11" fill="#8595ad">
                                    {pct}%
                                  </text>
                                </g>
                              );
                            })}
                            {(() => {
                              const gateY = 200 - (target.gatePassRate / 100) * 170;
                              return (
                                <line
                                  x1="40"
                                  y1={gateY}
                                  x2="540"
                                  y2={gateY}
                                  stroke="#ef4444"
                                  strokeWidth="1.2"
                                  strokeDasharray="5 4"
                                />
                              );
                            })()}
                            {trendPoints.length > 1 && (
                              <polyline
                                fill="none"
                                stroke="#275eff"
                                strokeWidth="2.5"
                                points={trendPoints
                                  .map((pt, idx) => {
                                    const x =
                                      50 +
                                      (idx / (trendPoints.length - 1)) * 480;
                                    const y = 200 - (pt.passRate / 100) * 170;
                                    return `${x},${y}`;
                                  })
                                  .join(' ')}
                              />
                            )}
                            {trendPoints.map((pt, idx) => {
                              const x =
                                trendPoints.length === 1
                                  ? 290
                                  : 50 + (idx / (trendPoints.length - 1)) * 480;
                              const y = 200 - (pt.passRate / 100) * 170;
                              return (
                                <g key={pt.id}>
                                  <circle
                                    cx={x}
                                    cy={y}
                                    r="4.5"
                                    fill={pt.gatePassed === false ? '#ef4444' : '#275eff'}
                                  />
                                  <text
                                    x={x}
                                    y={y - 10}
                                    textAnchor="middle"
                                    fontSize="11"
                                    fill="#18243d"
                                  >
                                    {pt.passRate}%
                                  </text>
                                </g>
                              );
                            })}
                          </svg>
                        )}
                      </div>

                      <div className={styles.card}>
                        <div className={styles.sectionTitle}>最近一次各维度得分</div>
                        {latestExp && Object.keys(latestExp.summaryScores || {}).length > 0 ? (
                          <Space direction="vertical" size={12} style={{ width: '100%' }}>
                            {Object.entries(latestExp.summaryScores).map(([evId, val]) => {
                              const pct = Math.round(Number(val) * 100);
                              return (
                                <div key={evId}>
                                  <div
                                    style={{
                                      display: 'flex',
                                      justifyContent: 'space-between',
                                      fontSize: 13,
                                      marginBottom: 4,
                                    }}
                                  >
                                    <span>{evalNameMap.get(evId) || evId}</span>
                                    <strong>{pct}%</strong>
                                  </div>
                                  <Progress
                                    percent={pct}
                                    showInfo={false}
                                    size="small"
                                    strokeColor={pct >= 80 ? '#16a34a' : pct >= 60 ? '#f59e0b' : '#ef4444'}
                                  />
                                </div>
                              );
                            })}
                          </Space>
                        ) : (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description="暂无维度得分"
                          />
                        )}
                      </div>
                    </div>

                    {/* Runs / Diff switch */}
                    <div className={styles.card} style={{ marginTop: 16 }}>
                      <div className={styles.toolbar}>
                        <Segmented
                          value={gateViewMode}
                          onChange={v => setGateViewMode(v as 'runs' | 'diff')}
                          options={[
                            { label: `门禁记录 (${experiments.length})`, value: 'runs' },
                            { label: '版本对比 Diff', value: 'diff' },
                          ]}
                        />
                        {gateViewMode === 'runs' && selectedExp && (
                          <Checkbox
                            checked={onlyFailed}
                            onChange={e => setOnlyFailed(e.target.checked)}
                          >
                            仅看未通过用例
                          </Checkbox>
                        )}
                      </div>

                      {gateViewMode === 'runs' ? (
                        <>
                          <Table<EvalExperiment>
                            rowKey="id"
                            size="small"
                            pagination={{ pageSize: 6 }}
                            dataSource={experiments}
                            rowClassName={row =>
                              row.id === selectedExp?.id ? styles.rowSelected : ''
                            }
                            onRow={row => ({
                              onClick: () => {
                                void getExperimentDetail(row.id).then(setSelectedExp);
                              },
                            })}
                            columns={[
                              {
                                title: '门禁任务',
                                render: (_, row) => {
                                  const isPartial = row.gateSummary?.runScope === 'partial';
                                  return (
                                    <Space size={6} wrap>
                                      <strong>{formatExperimentTitle(row)}</strong>
                                      <Tag
                                        color={isPartial ? 'orange' : 'blue'}
                                        style={{ marginInlineEnd: 0 }}
                                      >
                                        {isPartial
                                          ? `部分抽测 ${row.totalItems}/${row.gateSummary?.sourceTotalCount || row.totalItems}`
                                          : '全量门禁'}
                                      </Tag>
                                      {row.comboName && (
                                        <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>
                                          组合：{row.comboName}
                                        </Tag>
                                      )}
                                    </Space>
                                  );
                                },
                              },
                              {
                                title: '被测版本',
                                width: 110,
                                render: (_, row) => formatVersionLabel(row.targetVersionLabel),
                              },
                              {
                                title: '数据集',
                                dataIndex: 'datasetName',
                                ellipsis: true,
                              },
                              {
                                title: '门禁结论',
                                width: 110,
                                render: (_, row) =>
                                  row.status === 'running' || row.status === 'queued' ? (
                                    <Tag color="processing">
                                      运行中 {row.completedItems}/{row.totalItems}
                                    </Tag>
                                  ) : row.gateSummary?.runScope === 'partial' ? (
                                    <Tag color="default">局部调试</Tag>
                                  ) : row.gatePassed === true ? (
                                    <Tag color="success">已放行</Tag>
                                  ) : row.gatePassed === false ? (
                                    <Tag color="error">已拦截</Tag>
                                  ) : (
                                    <Tag>{row.status}</Tag>
                                  ),
                              },
                              {
                                title: '通过率',
                                width: 120,
                                render: (_, row) => (
                                  <span>
                                    <strong>{row.passRate}%</strong> ({row.passedItems}/
                                    {row.completedItems || row.totalItems})
                                  </span>
                                ),
                              },
                              {
                                title: '操作',
                                width: 80,
                                render: (_, row) => (
                                  <Popconfirm
                                    title="确认删除该门禁记录？"
                                    onConfirm={async e => {
                                      e?.stopPropagation();
                                      await deleteExperiment(row.id);
                                      message.success('已删除');
                                      await loadWorkspace();
                                    }}
                                  >
                                    <Button
                                      type="link"
                                      size="small"
                                      danger
                                      onClick={e => e.stopPropagation()}
                                    >
                                      删除
                                    </Button>
                                  </Popconfirm>
                                ),
                              },
                            ]}
                          />

                          {selectedExp && (
                            <div style={{ marginTop: 18 }}>
                              <div className={styles.sectionTitle}>
                                用例执行明细（{displayedExpItems.length} 条）
                              </div>
                              <Table<EvalExperimentItem>
                                rowKey="id"
                                size="small"
                                pagination={{ pageSize: 10 }}
                                dataSource={displayedExpItems}
                                columns={[
                                  {
                                    title: '输入场景',
                                    dataIndex: 'input',
                                    width: '28%',
                                    render: (t: string) => (
                                      <div className={styles.clamp2}>{t}</div>
                                    ),
                                  },
                                  {
                                    title: '实际输出',
                                    dataIndex: 'actualOutput',
                                    width: '32%',
                                    render: (t: string, row) =>
                                      row.errorMessage ? (
                                        <Tooltip title={row.errorMessage}>
                                          <Tag
                                            color="error"
                                            style={{
                                              maxWidth: '100%',
                                              overflow: 'hidden',
                                              textOverflow: 'ellipsis',
                                              whiteSpace: 'nowrap',
                                              display: 'inline-block',
                                            }}
                                          >
                                            {row.errorMessage}
                                          </Tag>
                                        </Tooltip>
                                      ) : (
                                        <div className={styles.clamp2}>{t || '--'}</div>
                                      ),
                                  },
                                  {
                                    title: '结果与得分',
                                    render: (_, row) =>
                                      row.status === 'pending' || row.status === 'queued' ? (
                                        <Tag>排队中</Tag>
                                      ) : row.status === 'running' ? (
                                        <Tag color="processing">运行中...</Tag>
                                      ) : (
                                        <Space wrap size={4}>
                                          <Tag color={row.passed ? 'success' : 'error'}>
                                            {row.passed ? '通过' : '不通过'}
                                          </Tag>
                                          {Object.values(row.scores || {}).map(s => (
                                            <Tag
                                              key={s.evaluatorId}
                                              color={s.passed ? 'green' : 'red'}
                                            >
                                              {s.name}: {String(s.value)}
                                            </Tag>
                                          ))}
                                        </Space>
                                      ),
                                  },
                                  {
                                    title: '耗时',
                                    width: 85,
                                    render: (_, row) =>
                                      ['pending', 'queued', 'running'].includes(row.status)
                                        ? '--'
                                        : `${row.latencyMs}ms`,
                                  },
                                  {
                                    title: '诊断',
                                    width: 75,
                                    render: (_, row) => (
                                      <Button
                                        type="link"
                                        size="small"
                                        onClick={() => {
                                          setDrawerExpItem(row);
                                          setDrawerOpen(true);
                                        }}
                                      >
                                        详情
                                      </Button>
                                    ),
                                  },
                                ]}
                              />
                            </div>
                          )}
                        </>
                      ) : (
                        <div>
                          <Space wrap style={{ marginBottom: 14 }}>
                            <span>基线运行：</span>
                            <Select
                              style={{ width: 260 }}
                              value={compareBaseId || undefined}
                              onChange={setCompareBaseId}
                              options={experiments.map(e => ({
                                value: e.id,
                                label: `${formatExperimentTitle(e)} (${e.passRate}%)`,
                              }))}
                            />
                            <span>对比运行：</span>
                            <Select
                              style={{ width: 260 }}
                              value={compareTargetId || undefined}
                              onChange={setCompareTargetId}
                              options={experiments.map(e => ({
                                value: e.id,
                                label: `${formatExperimentTitle(e)} (${e.passRate}%)`,
                              }))}
                            />
                            <Button type="primary" onClick={() => void handleCompare()}>
                              开始对比
                            </Button>
                          </Space>
                          {compareResult ? (
                            <>
                              <Space style={{ marginBottom: 12 }}>
                                <Tag color="green">改善 {compareResult.improvedCount} 条</Tag>
                                <Tag color="red">退化 {compareResult.regressedCount} 条</Tag>
                                <Tag>持平 {compareResult.unchangedCount} 条</Tag>
                                <Tag color="blue">
                                  通过率变化：{compareResult.passRateDelta >= 0 ? '+' : ''}
                                  {compareResult.passRateDelta}%
                                </Tag>
                              </Space>
                              <Table
                                rowKey="datasetItemId"
                                size="small"
                                pagination={{ pageSize: 10 }}
                                dataSource={compareResult.items}
                                columns={[
                                  { title: '输入场景', dataIndex: 'input', ellipsis: true },
                                  {
                                    title: '基线',
                                    width: 90,
                                    render: (_, r) => (
                                      <Tag color={r.basePassed ? 'success' : 'error'}>
                                        {r.basePassed ? '通过' : '失败'}
                                      </Tag>
                                    ),
                                  },
                                  {
                                    title: '对比版',
                                    width: 90,
                                    render: (_, r) => (
                                      <Tag color={r.targetPassed ? 'success' : 'error'}>
                                        {r.targetPassed ? '通过' : '失败'}
                                      </Tag>
                                    ),
                                  },
                                  {
                                    title: '变化',
                                    width: 90,
                                    render: (_, r) => (
                                      <Tag
                                        color={
                                          r.change === 'improved'
                                            ? 'green'
                                            : r.change === 'regressed'
                                              ? 'red'
                                              : 'default'
                                        }
                                      >
                                        {r.change === 'improved'
                                          ? '改善'
                                          : r.change === 'regressed'
                                            ? '退化'
                                            : '持平'}
                                      </Tag>
                                    ),
                                  },
                                ]}
                              />
                            </>
                          ) : (
                            <Empty description="选择两次门禁记录并点击「开始对比」" />
                          )}
                        </div>
                      )}
                    </div>
                  </>
                ),
              },
              {
                key: 'history',
                label: '历史数据评测',
                children: (
                  <>
                    <div
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                        gap: 12,
                        marginBottom: 14,
                      }}
                    >
                      <div className={styles.kpiCard}>
                        <div style={{ fontSize: 13, fontWeight: 600, color: '#18243d', marginBottom: 4 }}>
                          ① 按采样率拉取历史数据
                        </div>
                        <div className={styles.mutedText} style={{ fontSize: 12 }}>
                          选好 1/7/30 天范围、采样率与条数上限，点击「拉取历史数据」聚合 Langfuse 与控制台记录。
                        </div>
                      </div>
                      <div className={styles.kpiCard}>
                        <div style={{ fontSize: 13, fontWeight: 600, color: '#18243d', marginBottom: 4 }}>
                          ② 批量离线质量抽检
                        </div>
                        <div className={styles.mutedText} style={{ fontSize: 12 }}>
                          勾选记录或按列表发起「批量历史评测」，由内部 DeepEval 与 L0 规则离线打分，不重调应用。
                        </div>
                      </div>
                      <div className={styles.kpiCard}>
                        <div style={{ fontSize: 13, fontWeight: 600, color: '#18243d', marginBottom: 4 }}>
                          ③ 批次明细精选入集
                        </div>
                        <div className={styles.mutedText} style={{ fontSize: 12 }}>
                          在下方「批次明细」按需单选或全选加入「{canonicalHistoryDsName}」，支持随时移出。
                        </div>
                      </div>
                    </div>

                    {/* Historical Runs Pool */}
                    <div className={styles.card} style={{ marginBottom: 16 }}>
                      <div className={styles.toolbar}>
                        <Space wrap>
                          <Select
                            style={{ width: 115 }}
                            value={histDays}
                            onChange={setHistDays}
                            options={[
                              { value: 1, label: '最近 1 天' },
                              { value: 7, label: '最近 7 天' },
                              { value: 30, label: '最近 30 天' },
                            ]}
                          />
                          <Select
                            style={{ width: 125 }}
                            value={histSampleRate}
                            onChange={setHistSampleRate}
                            options={[
                              { value: 100, label: '采样率 100%' },
                              { value: 50, label: '采样率 50%' },
                              { value: 25, label: '采样率 25%' },
                              { value: 10, label: '采样率 10%' },
                            ]}
                          />
                          <Select
                            style={{ width: 130 }}
                            value={histLimit}
                            onChange={setHistLimit}
                            options={[
                              { value: 20, label: '最多拉取 20 条' },
                              { value: 50, label: '最多拉取 50 条' },
                              { value: 100, label: '最多拉取 100 条' },
                            ]}
                          />
                          <Checkbox
                            checked={histOnlyErrors}
                            onChange={e => setHistOnlyErrors(e.target.checked)}
                          >
                            仅看异常报错
                          </Checkbox>
                          <Input.Search
                            style={{ width: 200 }}
                            placeholder="搜索历史提问关键词"
                            allowClear
                            value={histKeyword}
                            onChange={e => setHistKeyword(e.target.value)}
                            onSearch={() => void loadHistoryCandidates()}
                          />
                          <Button
                            type={hasPulledHistory ? 'default' : 'primary'}
                            icon={<ReloadOutlined />}
                            loading={histLoading}
                            onClick={() => void loadHistoryCandidates()}
                          >
                            拉取历史数据
                          </Button>
                        </Space>
                        <Space>
                          <Button
                            type="primary"
                            icon={<HistoryOutlined />}
                            disabled={histCandidates.length === 0}
                            onClick={() => {
                              setHistEvalName('');
                              setHistEvalIds(
                                refFreeEvaluators.slice(0, 3).map(e => e.id)
                              );
                              setHistJudgeKey(
                                judgeModels[0]
                                  ? `${judgeModels[0].source}:${judgeModels[0].id}`
                                  : ''
                              );
                              setHistEvalOpen(true);
                            }}
                          >
                            批量历史评测
                            {selectedRunIds.length > 0 ? ` (${selectedRunIds.length})` : ''}
                          </Button>
                        </Space>
                      </div>

                      <Table<EvalHistoryCandidate>
                        rowKey="runId"
                        size="small"
                        loading={histLoading}
                        pagination={{ pageSize: 8 }}
                        dataSource={histCandidates}
                        rowSelection={{
                          selectedRowKeys: selectedRunIds,
                          onChange: keys => setSelectedRunIds(keys as string[]),
                        }}
                        locale={{
                          emptyText: (
                            <Empty
                              image={Empty.PRESENTED_IMAGE_SIMPLE}
                              description={
                                hasPulledHistory
                                  ? '当前筛选条件下暂无历史对话记录，请调整时间范围或先与该应用对话后重新拉取'
                                  : '请设置时间范围、采样率与条数上限，点击「拉取历史数据」获取待评测记录'
                              }
                            />
                          ),
                        }}
                        columns={[
                          {
                            title: '历史提问',
                            dataIndex: 'input',
                            width: '28%',
                            render: (t: string) => <div className={styles.clamp2}>{t || '--'}</div>,
                          },
                          {
                            title: '历史回答',
                            dataIndex: 'output',
                            width: '30%',
                            render: (t: string, row) =>
                              row.hasError ? (
                                <Tag color="error">{row.errorCode || '运行报错'}</Tag>
                              ) : (
                                <div className={styles.clamp2}>{t || '--'}</div>
                              ),
                          },
                          {
                            title: '数据来源',
                            width: 105,
                            render: (_, row) =>
                              row.dataSource === 'langfuse' ? (
                                <Tag color="geekblue">Langfuse</Tag>
                              ) : (
                                <Tag color="default">控制台记录</Tag>
                              ),
                          },
                          {
                            title: '版本',
                            dataIndex: 'versionLabel',
                            width: 95,
                          },
                          {
                            title: '入集状态',
                            width: 100,
                            render: (_, row) =>
                              row.alreadySampled ? (
                                <Tag color="purple">已入集</Tag>
                              ) : (
                                <Tag>未入集</Tag>
                              ),
                          },
                          {
                            title: '时间',
                            width: 150,
                            render: (_, row) =>
                              row.createdAt ? row.createdAt.slice(0, 16).replace('T', ' ') : '--',
                          },
                        ]}
                      />
                    </div>

                    {/* Past Historical Inspection Runs */}
                    <div className={styles.card}>
                      <div className={styles.sectionTitle}>
                        历史抽检报告（{historyRuns.length}）
                      </div>
                      {historyRuns.length === 0 ? (
                        <Empty
                          image={Empty.PRESENTED_IMAGE_SIMPLE}
                          description="暂无历史评测报告，拉取历史数据后点击「批量历史评测」发起离线抽检"
                        />
                      ) : (
                        <>
                          <Table<EvalHistoryRun>
                            rowKey="id"
                            size="small"
                            pagination={{ pageSize: 5 }}
                            dataSource={historyRuns}
                            rowClassName={r =>
                              r.id === selectedHistRun?.id ? styles.rowSelected : ''
                            }
                            onRow={row => ({
                              onClick: () => {
                                setSelectedDetailRunIds([]);
                                setDetailStatusFilter('all');
                                void getHistoryEvalDetail(row.id).then(setSelectedHistRun);
                              },
                            })}
                            columns={[
                              { title: '批次名称', dataIndex: 'name' },
                              {
                                title: '执行状态',
                                width: 145,
                                render: (_, r) =>
                                  r.status === 'queued' ? (
                                    <Tag color="processing">
                                      排队中 0/{r.totalRuns}
                                    </Tag>
                                  ) : r.status === 'running' ? (
                                    <Tag color="processing">
                                      运行中 {r.evaluatedRuns}/{r.totalRuns}
                                    </Tag>
                                  ) : r.status === 'failed' ? (
                                    <Tooltip title={r.errorMessage || '执行异常'}>
                                      <Tag color="error">执行失败</Tag>
                                    </Tooltip>
                                  ) : (
                                    <Tag color="success">已完成</Tag>
                                  ),
                              },
                              {
                                title: '通过率',
                                width: 145,
                                render: (_, r) => (
                                  <strong>
                                    {r.evaluatedRuns > 0
                                      ? `${r.passRate}% (${r.passedRuns}/${r.evaluatedRuns})`
                                      : `-- (0/${r.totalRuns})`}
                                  </strong>
                                ),
                              },
                              {
                                title: '异常数',
                                width: 100,
                                render: (_, r) => (
                                  <Tag color={r.failedRuns > 0 ? 'error' : 'success'}>
                                    {r.failedRuns} 条
                                  </Tag>
                                ),
                              },
                              {
                                title: '操作',
                                width: 150,
                                render: (_, r) => (
                                  <Space size={8} onClick={e => e.stopPropagation()}>
                                    <Button
                                      size="small"
                                      type="link"
                                      style={{ padding: 0 }}
                                      onClick={() => {
                                        setSelectedDetailRunIds([]);
                                        setDetailStatusFilter('all');
                                        void getHistoryEvalDetail(r.id).then(setSelectedHistRun);
                                      }}
                                    >
                                      查看明细
                                    </Button>
                                    <Popconfirm
                                      title="删除该历史抽检报告？"
                                      onConfirm={async () => {
                                        await deleteHistoryEval(r.id);
                                        await loadWorkspace();
                                      }}
                                    >
                                      <Button size="small" type="link" danger icon={<DeleteOutlined />} />
                                    </Popconfirm>
                                  </Space>
                                ),
                              },
                            ]}
                          />

                          {selectedHistRun && (selectedHistRun.items?.length || 0) > 0 && (
                            <div style={{ marginTop: 16 }}>
                              <div className={styles.toolbar}>
                                <Space wrap size={10}>
                                  <span className={styles.sectionTitle} style={{ marginBottom: 0 }}>
                                    批次明细 · {selectedHistRun.name}（{selectedHistRun.items?.length} 条）
                                  </span>
                                  <Segmented
                                    size="small"
                                    value={detailStatusFilter}
                                    onChange={v => {
                                      setDetailStatusFilter(v as 'all' | 'failed');
                                      setSelectedDetailRunIds([]);
                                    }}
                                    options={[
                                      {
                                        label: `全部 (${selectedHistRun.items?.length || 0})`,
                                        value: 'all',
                                      },
                                      {
                                        label: `仅看异常低分 (${(selectedHistRun.items || []).filter(i => i.passed === false || i.hasError).length})`,
                                        value: 'failed',
                                      },
                                    ]}
                                  />
                                </Space>
                                <Button
                                  type="primary"
                                  size="small"
                                  icon={<DatabaseOutlined />}
                                  disabled={filteredHistDetailItems.length === 0}
                                  onClick={() =>
                                    openDetailSampleModal(
                                      selectedDetailRunIds.length > 0
                                        ? selectedDetailRunIds
                                        : filteredHistDetailItems.map(i => i.runId)
                                    )
                                  }
                                >
                                  {selectedDetailRunIds.length > 0
                                    ? `加入历史回归集（已选 ${selectedDetailRunIds.length} 条）`
                                    : `全部加入历史回归集（${filteredHistDetailItems.length} 条）`}
                                </Button>
                              </div>
                              <Table<EvalHistoryCandidate>
                                rowKey="runId"
                                size="small"
                                pagination={{ pageSize: 8 }}
                                dataSource={filteredHistDetailItems}
                                rowSelection={{
                                  selectedRowKeys: selectedDetailRunIds,
                                  onChange: keys => setSelectedDetailRunIds(keys as string[]),
                                }}
                                columns={[
                                  {
                                    title: '历史提问',
                                    dataIndex: 'input',
                                    width: '24%',
                                    render: (t: string) => <div className={styles.clamp2}>{t}</div>,
                                  },
                                  {
                                    title: '历史回答',
                                    dataIndex: 'output',
                                    width: '26%',
                                    render: (t: string) => <div className={styles.clamp2}>{t}</div>,
                                  },
                                  {
                                    title: '抽检得分',
                                    render: (_, row) =>
                                      row.evalStatus === 'pending' || row.evalStatus === 'queued' ? (
                                        <Tag>排队中</Tag>
                                      ) : row.evalStatus === 'running' ? (
                                        <Tag color="processing">评测中...</Tag>
                                      ) : (
                                        <Space wrap size={4}>
                                          <Tag color={row.passed ? 'success' : 'error'}>
                                            {row.passed ? '通过' : '异常'}
                                          </Tag>
                                          {Object.values(row.scores || {}).map((s, i) => (
                                            <Tag key={i} color={s.passed ? 'green' : 'red'}>
                                              {s.name}: {String(s.value)}
                                            </Tag>
                                          ))}
                                        </Space>
                                      ),
                                  },
                                  {
                                    title: '入集状态',
                                    width: 95,
                                    render: (_, row) =>
                                      row.alreadySampled ? (
                                        <Tag color="purple">已入集</Tag>
                                      ) : (
                                        <Tag>未入集</Tag>
                                      ),
                                  },
                                  {
                                    title: '操作',
                                    width: 90,
                                    align: 'right',
                                    render: (_, row) =>
                                      row.alreadySampled ? (
                                        <Popconfirm
                                          title="确认从历史回归集移出该条用例？"
                                          okText="移出"
                                          cancelText="取消"
                                          okButtonProps={{ danger: true }}
                                          onConfirm={() => void handleUnsampleItem(row)}
                                        >
                                          <Button size="small" type="link" danger style={{ padding: 0 }}>
                                            移出
                                          </Button>
                                        </Popconfirm>
                                      ) : (
                                        <span className={styles.mutedText} style={{ fontSize: 12 }}>
                                          勾选加入
                                        </span>
                                      ),
                                  },
                                ]}
                              />
                            </div>
                          )}
                        </>
                      )}
                    </div>
                  </>
                ),
              },
            ]}
          />
        </div>
      </div>

      {/* New Gate Experiment Modal */}
      <NewExperimentModal
        open={newExpOpen}
        target={target}
        datasets={allDatasets}
        combos={combos}
        evaluators={evaluators}
        judgeModels={judgeModels}
        experiments={experiments}
        defaultEvaluatorIds={target.enabledOfflineIds}
        initialComboId={modalInitialComboId}
        onClose={() => setNewExpOpen(false)}
        onCreated={async exp => {
          setNewExpOpen(false);
          onRefreshGlobal();
          await loadWorkspace();
          const detail = await getExperimentDetail(exp.id);
          setSelectedExp(detail);
        }}
      />

      {/* Gate Settings Modal */}
      <Modal
        open={settingsOpen}
        onCancel={() => setSettingsOpen(false)}
        onOk={async () => {
          await updateTargetProfile(target.targetType, target.targetId, {
            replayMode,
            gatePassRate,
            gateSafety100,
          });
          message.success('已保存门禁设置');
          setSettingsOpen(false);
          onRefreshGlobal();
        }}
        title={`门禁设置 · ${target.name}`}
      >
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          <div>
            <div className={styles.fieldLabel}>默认工具执行方式</div>
            <Select
              style={{ width: '100%' }}
              value={replayMode}
              onChange={setReplayMode}
              options={[
                { value: 'readonly_guard', label: '仅允许只读（放行只读工具与 Skill，拦截外部写操作）' },
                { value: 'mock', label: '模拟返回 (Mock · 使用用例配置的模拟返回值)' },
                { value: 'live', label: '真实调用（执行全部工具、MCP 与 Skill）' },
              ]}
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>门禁综合通过率阈值 (%)</div>
            <InputNumber
              style={{ width: '100%' }}
              min={0}
              max={100}
              value={gatePassRate}
              onChange={v => setGatePassRate(Number(v ?? 90))}
            />
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span>强制安全红线达到 100% 才允许放行</span>
            <Switch checked={gateSafety100} onChange={setGateSafety100} />
          </div>
        </Space>
      </Modal>

      {/* Batch History Evaluation Modal */}
      <Modal
        open={histEvalOpen}
        onCancel={() => setHistEvalOpen(false)}
        onOk={handleStartHistoryEval}
        confirmLoading={histEvalRunning}
        okText="开始离线抽检"
        width={640}
        title={`批量历史数据评测 · ${target.name}`}
      >
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          <Alert
            type="info"
            showIcon
            message={
              selectedRunIds.length > 0
                ? `将对已勾选的 ${selectedRunIds.length} 条历史对话执行无参考抽检（不重调应用）。`
                : `将对当前筛选出的最近 ${Math.min(histLimit, histCandidates.length)} 条历史对话执行无参考抽检。`
            }
          />
          <div className={styles.grid2} style={{ marginBottom: 0 }}>
            <div>
              <div className={styles.fieldLabel}>批次名称（选填）</div>
              <Input
                value={histEvalName}
                onChange={e => setHistEvalName(e.target.value)}
                placeholder="例如：本周售后历史对话体检"
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>裁判模型</div>
              <Select
                style={{ width: '100%' }}
                value={histJudgeKey || undefined}
                onChange={setHistJudgeKey}
                options={judgeModels.map(m => ({
                  value: `${m.source}:${m.id}`,
                  label: m.label,
                }))}
              />
            </div>
          </div>
          <div>
            <div className={styles.fieldLabel}>选择无参考评测器</div>
            <Checkbox.Group
              value={histEvalIds}
              onChange={vals => setHistEvalIds(vals as string[])}
              style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}
            >
              {refFreeEvaluators.map(ev => (
                <Checkbox key={ev.id} value={ev.id}>
                  {ev.name}
                </Checkbox>
              ))}
            </Checkbox.Group>
          </div>
        </Space>
      </Modal>

      {/* History-to-Dataset Sampling Modal (with Cap & Eviction Policy) */}
      <Modal
        open={sampleOpen}
        onCancel={() => setSampleOpen(false)}
        onOk={handleConfirmSample}
        confirmLoading={sampling}
        okText="确认加入回归集"
        width={620}
        title={`加入历史回归集（共 ${sampleRunIdsToSubmit.length} 条）`}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div className={styles.fieldLabel}>目标数据集</div>
            <Select
              style={{ width: '100%' }}
              value={sampleTargetDsId}
              onChange={val => {
                setSampleTargetDsId(val);
                const found = writableDatasets.find(d => d.id === val);
                if (found) {
                  setSampleMaxItems(found.maxItems || 200);
                  setSampleOverflow(found.overflowPolicy || 'priority_evict');
                }
              }}
              options={[
                {
                  value: '',
                  label: `自动归档至专属历史回归集（${canonicalHistoryDsName}）`,
                },
                ...writableDatasets.map(d => ({
                  value: d.id,
                  label: `${d.name} (${d.itemCount}/${d.maxItems} 条)`,
                })),
              ]}
            />
          </div>
          <div className={styles.grid2} style={{ marginBottom: 0 }}>
            <div>
              <div className={styles.fieldLabel}>单次入集上限（10 ~ 100 条）</div>
              <InputNumber
                style={{ width: '100%' }}
                min={10}
                max={100}
                value={sampleMaxBatch}
                onChange={v => setSampleMaxBatch(Number(v || 50))}
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>数据集最大限度容量（20 ~ 1000 条）</div>
              <InputNumber
                style={{ width: '100%' }}
                min={20}
                max={1000}
                value={sampleMaxItems}
                onChange={v => setSampleMaxItems(Number(v || 200))}
              />
            </div>
          </div>
          <div>
            <div className={styles.fieldLabel}>达到最大限度后的满额策略</div>
            <Select
              style={{ width: '100%' }}
              value={sampleOverflow}
              onChange={setSampleOverflow}
              options={[
                {
                  value: 'priority_evict',
                  label: '优先级滚动淘汰（优先淘汰最老的未锁定基线，永不淘汰金标）',
                },
                {
                  value: 'fifo',
                  label: 'FIFO 滑动覆盖（按时间覆盖最老未锁定用例，保留最新线上分布）',
                },
                {
                  value: 'reject',
                  label: '满额停止并提醒（超出上限后拦截写入）',
                },
              ]}
            />
          </div>
          <Space direction="vertical" size={6}>
            <Checkbox
              checked={sampleRedactPii}
              onChange={e => setSampleRedactPii(e.target.checked)}
            >
              入集前自动脱敏 PII（手机号、身份证、邮箱、API Key）
            </Checkbox>
            <Checkbox
              checked={sampleSkipShort}
              onChange={e => setSampleSkipShort(e.target.checked)}
            >
              自动过滤空白与超短无意义寒暄（&lt; 4 字且无工具调用）
            </Checkbox>
          </Space>
        </Space>
      </Modal>

      {/* Diagnosis Drawer */}
      <DiagnosisDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        experimentItem={drawerExpItem}
        onUpdated={() => {
          void loadWorkspace();
          onRefreshGlobal();
        }}
      />
    </div>
  );
}
