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
  message,
} from 'antd';
import {
  ArrowLeftOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  compareExperimentsApi,
  createDataset,
  createDatasetItem,
  createOnlineRule,
  deleteDatasetItem,
  deleteOnlineRule,
  getDatasetDetail,
  getExperimentDetail,
  listDatasets,
  listExperiments,
  listOnlineRules,
  listReviews,
  listTargetTraces,
  runBatchOnlineEval,
  updateDatasetItem,
  updateOnlineRule,
  updateTargetProfile,
  type EvalCompareResult,
  type EvalDataset,
  type EvalDatasetItem,
  type EvalEvaluator,
  type EvalExperiment,
  type EvalExperimentItem,
  type EvalLiveTraceRow,
  type EvalOnlineRule,
  type EvalReviewItem,
  type EvalSuite,
  type EvalTargetItem,
} from '@/services/evaluations';
import NewExperimentModal from './NewExperimentModal';
import DiagnosisDrawer from './DiagnosisDrawer';
import styles from '../index.module.scss';

interface Props {
  target: EvalTargetItem;
  evaluators: EvalEvaluator[];
  suites: EvalSuite[];
  allDatasets: EvalDataset[];
  onBack: () => void;
  onOpenEvaluator: (ev: EvalEvaluator) => void;
  onRefreshGlobal: () => void;
}

export default function AgentWorkspace({
  target,
  evaluators,
  suites,
  allDatasets,
  onBack,
  onOpenEvaluator,
  onRefreshGlobal,
}: Props): ReactElement {
  const [activeTab, setActiveTab] = useState('overview');
  const [offlineMode, setOfflineMode] = useState<'runs' | 'diff'>('runs');
  const [onlyFailed, setOnlyFailed] = useState(false);

  const [experiments, setExperiments] = useState<EvalExperiment[]>([]);
  const [selectedExp, setSelectedExp] = useState<EvalExperiment | null>(null);
  const [compareBaseId, setCompareBaseId] = useState<string>('');
  const [compareTargetId, setCompareTargetId] = useState<string>('');
  const [compareResult, setCompareResult] = useState<EvalCompareResult | null>(null);

  const [rules, setRules] = useState<EvalOnlineRule[]>([]);
  const [liveTraces, setLiveTraces] = useState<EvalLiveTraceRow[]>([]);
  const [traceFilter, setTraceFilter] = useState<'all' | 'error'>('all');
  const [reviews, setReviews] = useState<EvalReviewItem[]>([]);

  const [agentDatasets, setAgentDatasets] = useState<EvalDataset[]>([]);
  const [activeDsDetail, setActiveDsDetail] = useState<EvalDataset | null>(null);
  const [linkDsOpen, setLinkDsOpen] = useState(false);
  const [linkedDsIds, setLinkedDsIds] = useState<string[]>(
    target.linkedDatasetIds || []
  );
  const [newDsOpen, setNewDsOpen] = useState(false);
  const [newDsName, setNewDsName] = useState('');
  const [newDsTier, setNewDsTier] = useState<'Regression' | 'Golden' | 'Edge'>('Regression');

  const [itemModalOpen, setItemModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<EvalDatasetItem | null>(null);
  const [itemInput, setItemInput] = useState('');
  const [itemExpected, setItemExpected] = useState('');
  const [itemTools, setItemTools] = useState('');
  const [itemMockJson, setItemMockJson] = useState('{}');

  const [newExpOpen, setNewExpOpen] = useState(false);
  const [ruleModalOpen, setRuleModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<EvalOnlineRule | null>(null);
  const [ruleName, setRuleName] = useState('生产流量无参考忠实度抽检');
  const [ruleTarget, setRuleTarget] = useState<'observation' | 'trace'>('observation');
  const [ruleSample, setRuleSample] = useState(15);
  const [ruleExtra, setRuleExtra] = useState<'all' | 'tool_err' | 'feedback'>('all');
  const [ruleEvalIds, setRuleEvalIds] = useState<string[]>([]);

  const [batchOpen, setBatchOpen] = useState(false);
  const [batchEvalId, setBatchEvalId] = useState('');
  const [batchLimit, setBatchLimit] = useState(20);
  const [batchRunning, setBatchRunning] = useState(false);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerReview, setDrawerReview] = useState<EvalReviewItem | null>(null);
  const [drawerExpItem, setDrawerExpItem] = useState<EvalExperimentItem | null>(null);

  const [offlineIds, setOfflineIds] = useState<string[]>(target.enabledOfflineIds);
  const [onlineIds, setOnlineIds] = useState<string[]>(target.enabledOnlineIds);
  const [suiteId, setSuiteId] = useState<string>(target.suiteId);
  const [replayMode, setReplayMode] = useState(target.replayMode);
  const [gatePassRate, setGatePassRate] = useState(target.gatePassRate);
  const [gateSafety100, setGateSafety100] = useState(target.gateSafety100);

  const loadDatasetDetail = useCallback(async (dsId: string) => {
    const detail = await getDatasetDetail(dsId);
    setActiveDsDetail(detail);
  }, []);

  const loadWorkspace = useCallback(async () => {
    const [exps, rls, rvs, dss, trResp] = await Promise.all([
      listExperiments({ targetType: target.targetType, targetId: target.targetId }),
      listOnlineRules({ targetType: target.targetType, targetId: target.targetId }),
      listReviews({ targetType: target.targetType, targetId: target.targetId }),
      listDatasets({ targetType: target.targetType, targetId: target.targetId }),
      listTargetTraces(target.targetType, target.targetId).catch(() => ({
        langfuseConfigured: false,
        traces: [],
      })),
    ]);
    setExperiments(exps);
    setRules(rls);
    setReviews(rvs);
    setAgentDatasets(dss);
    setLiveTraces(trResp.traces || []);

    const firstDs = dss[0];
    if (firstDs) {
      await loadDatasetDetail(firstDs.id);
    } else {
      setActiveDsDetail(null);
    }

    const latestExp = exps[0];
    const prevExp = exps[1];
    if (latestExp) {
      const detail = await getExperimentDetail(latestExp.id);
      setSelectedExp(detail);
      setCompareTargetId(latestExp.id);
      if (prevExp) {
        setCompareBaseId(prevExp.id);
        const cmp = await compareExperimentsApi(prevExp.id, latestExp.id);
        setCompareResult(cmp);
      } else {
        setCompareBaseId('');
        setCompareResult(null);
      }
    } else {
      setSelectedExp(null);
      setCompareResult(null);
    }
  }, [target.targetType, target.targetId, loadDatasetDetail]);

  useEffect(() => {
    setOfflineIds(target.enabledOfflineIds);
    setOnlineIds(target.enabledOnlineIds);
    setLinkedDsIds(target.linkedDatasetIds || []);
    setSuiteId(target.suiteId);
    setReplayMode(target.replayMode);
    setGatePassRate(target.gatePassRate);
    setGateSafety100(target.gateSafety100);
    void loadWorkspace();
  }, [target, loadWorkspace]);

  useEffect(() => {
    if (!selectedExp || !['queued', 'running'].includes(selectedExp.status)) return;
    const timer = window.setInterval(() => {
      void getExperimentDetail(selectedExp.id).then(detail => {
        setSelectedExp(detail);
        if (!['queued', 'running'].includes(detail.status)) {
          void loadWorkspace();
          onRefreshGlobal();
        }
      });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [selectedExp, loadWorkspace, onRefreshGlobal]);

  const handleRunCompare = async (baseId: string, targetId: string) => {
    setCompareBaseId(baseId);
    setCompareTargetId(targetId);
    if (!baseId || !targetId) {
      setCompareResult(null);
      return;
    }
    const cmp = await compareExperimentsApi(baseId, targetId);
    setCompareResult(cmp);
  };

  const onlineSafeEvaluators = evaluators.filter(e => !e.requiresReference);
  const officialSuites = suites.filter(s => s.readonly);
  const customSuites = suites.filter(s => !s.readonly);

  const saveProfilePatch = async (patch: Record<string, unknown>, tip: string) => {
    const res = await updateTargetProfile(
      target.targetType,
      target.targetId,
      patch
    );
    setSuiteId(res.suiteId);
    setOfflineIds(res.enabledOfflineIds);
    setOnlineIds(res.enabledOnlineIds);
    if (res.linkedDatasetIds) setLinkedDsIds(res.linkedDatasetIds);
    setReplayMode(res.replayMode);
    setGatePassRate(res.gatePassRate);
    setGateSafety100(res.gateSafety100);
    message.success(tip);
    onRefreshGlobal();
  };

  const openRuleModal = (rule: EvalOnlineRule | null) => {
    setEditingRule(rule);
    setRuleName(rule?.name || '生产流量无参考忠实度抽检');
    setRuleTarget(rule?.langfuseTarget || 'observation');
    setRuleSample(rule?.samplingRate ?? 15);
    setRuleExtra(rule?.extraCondition || 'all');
    setRuleEvalIds(
      rule?.evaluatorIds ||
        (onlineSafeEvaluators[0] ? [onlineSafeEvaluators[0].id] : [])
    );
    setRuleModalOpen(true);
  };

  const saveRule = async () => {
    if (!ruleName.trim() || ruleEvalIds.length === 0) {
      message.warning('请填写规则名称并至少选择 1 个无参考评估器');
      return;
    }
    if (editingRule) {
      await updateOnlineRule(editingRule.id, {
        name: ruleName.trim(),
        samplingRate: ruleSample,
        extraCondition: ruleExtra,
        evaluatorIds: ruleEvalIds,
      });
      message.success('已更新在线评估规则并同步 Langfuse v2');
    } else {
      await createOnlineRule({
        targetType: target.targetType,
        targetId: target.targetId,
        name: ruleName.trim(),
        langfuseTarget: ruleTarget,
        samplingRate: ruleSample,
        extraCondition: ruleExtra,
        evaluatorIds: ruleEvalIds,
        enabled: true,
      });
      message.success('已创建在线评估规则并同步 Langfuse v2');
    }
    setRuleModalOpen(false);
    void loadWorkspace();
  };

  const handleBatchEval = async () => {
    if (!batchEvalId) {
      message.warning('请选择无参考评估器');
      return;
    }
    setBatchRunning(true);
    try {
      const res = await runBatchOnlineEval({
        targetType: target.targetType,
        targetId: target.targetId,
        evaluatorId: batchEvalId,
        limit: batchLimit,
      });
      message.success(
        `历史 Trace 补跑完成：匹配 ${res.matchedObservations} 条，已评 ${res.evaluated} 条，异常 ${res.failed} 条`
      );
      setBatchOpen(false);
      void loadWorkspace();
    } finally {
      setBatchRunning(false);
    }
  };

  const handleCreateAgentDataset = async () => {
    if (!newDsName.trim()) {
      message.warning('请填写数据集名称');
      return;
    }
    const created = await createDataset({
      name: newDsName.trim(),
      tier: newDsTier,
      targetType: target.targetType,
      targetId: target.targetId,
    });
    message.success(`已创建数据集「${created.name}」并同步 Langfuse`);
    setNewDsOpen(false);
    setNewDsName('');
    await loadWorkspace();
    await loadDatasetDetail(created.id);
    onRefreshGlobal();
  };

  const openItemEditor = (it: EvalDatasetItem | null) => {
    setEditingItem(it);
    setItemInput(it?.input || '');
    setItemExpected(it?.expectedOutput || '');
    setItemTools((it?.expectedTools || []).join(', '));
    setItemMockJson(JSON.stringify(it?.mockToolResponses || {}, null, 2));
    setItemModalOpen(true);
  };

  const handleSaveDsItem = async () => {
    if (!activeDsDetail) return;
    if (!itemInput.trim()) {
      message.warning('请填写用户输入 (input)');
      return;
    }
    let parsedMock: Record<string, unknown> = {};
    try {
      parsedMock = itemMockJson.trim() ? JSON.parse(itemMockJson) : {};
    } catch {
      message.error('Mock 工具返回必须是合法 JSON 对象');
      return;
    }
    const payload = {
      input: itemInput.trim(),
      expectedOutput: itemExpected.trim(),
      expectedTools: itemTools
        .split(',')
        .map(s => s.trim())
        .filter(Boolean),
      mockToolResponses: parsedMock,
    };
    if (editingItem) {
      await updateDatasetItem(activeDsDetail.id, editingItem.id, payload);
      message.success('已更新用例');
    } else {
      await createDatasetItem(activeDsDetail.id, payload);
      message.success('已新增用例并同步 Langfuse');
    }
    setItemModalOpen(false);
    await loadDatasetDetail(activeDsDetail.id);
    const refreshedDs = await listDatasets({
      targetType: target.targetType,
      targetId: target.targetId,
    });
    setAgentDatasets(refreshedDs);
    onRefreshGlobal();
  };

  const latest = experiments[0];
  const prev = experiments[1];
  const passDelta =
    latest && prev ? Number((latest.passRate - prev.passRate).toFixed(1)) : null;
  const gatePassed = latest ? latest.passRate >= gatePassRate : false;

  // Build trend chart points (oldest -> newest, up to 6 experiments)
  const trendPoints = useMemo(() => {
    const ordered = [...experiments].slice(0, 6).reverse();
    if (ordered.length === 0) return [];
    const startX = 48;
    const endX = 480;
    const step = ordered.length > 1 ? (endX - startX) / (ordered.length - 1) : 0;
    return ordered.map((exp, idx) => {
      const x = ordered.length === 1 ? 260 : startX + idx * step;
      const clamped = Math.max(0, Math.min(100, exp.passRate));
      const y = 142 - (clamped / 100) * 110;
      return {
        id: exp.id,
        x,
        y,
        label: `#${idx + 1} ${exp.targetVersionLabel.replace('（当前草稿）', '')}`,
        rate: clamped,
      };
    });
  }, [experiments]);

  // Dimension breakdown from latest experiment summaryScores
  const dimensionRows = useMemo(() => {
    const summary = latest?.summaryScores || {};
    const ids = Object.keys(summary).length ? Object.keys(summary) : offlineIds;
    return ids.map(evId => {
      const ev = evaluators.find(e => e.id === evId);
      const raw = summary[evId];
      const offPct = raw !== undefined ? Math.round(raw * 100) : null;
      return {
        id: evId,
        name: ev?.name || evId,
        offPct,
        kappa: ev?.kappa ?? 1.0,
        evalType: ev?.evalType || 'llm_as_judge',
      };
    });
  }, [latest, offlineIds, evaluators]);

  const filteredExpItems = useMemo(() => {
    const rows = selectedExp?.items || [];
    return onlyFailed ? rows.filter(it => !it.passed) : rows;
  }, [selectedExp, onlyFailed]);

  const filteredLiveTraces = useMemo(() => {
    if (traceFilter === 'error') {
      return liveTraces.filter(
        t =>
          t.level === 'ERROR' ||
          t.scores.some(s => s.value === 0 || s.value === '0' || s.value === 'Fail')
      );
    }
    return liveTraces;
  }, [liveTraces, traceFilter]);

  const gateY = 142 - (Math.max(0, Math.min(100, gatePassRate)) / 100) * 110;

  return (
    <div>
      {/* 顶部单 Agent 上下文头部 */}
      <div className={styles.header}>
        <div>
          <Space style={{ marginBottom: 6 }} wrap>
            <Button size="small" icon={<ArrowLeftOutlined />} onClick={onBack}>
              返回 Agent 测评目录
            </Button>
            <Tag color={target.targetType === 'workflow' ? 'purple' : 'blue'}>
              {target.targetType === 'workflow' ? 'Workflow' : 'Agent'}
            </Tag>
            <Tag color={target.published ? 'green' : 'default'}>
              {target.published ? `已发布 · ${target.versionLabel}` : '构建草稿（未发布）'}
            </Tag>
            {target.caps.map(cap => (
              <Tag key={cap}>{cap}</Tag>
            ))}
          </Space>
          <h1 className={styles.title}>{target.name}</h1>
          <p className={styles.subtitle}>
            {target.description || '统一管理离线回归实验、在线抽检规则、数据集与评估器配置'}
          </p>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => void loadWorkspace()}>
            刷新数据
          </Button>
          <Button
            type="primary"
            icon={<PlayCircleOutlined />}
            onClick={() => setNewExpOpen(true)}
          >
            发起离线实验
          </Button>
        </Space>
      </div>

      <div className={styles.surface}>
        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          items={[
            /* ==================== Tab 1: 测评概览（对齐原型 3 段式看板） ==================== */
            {
              key: 'overview',
              label: '测评概览',
              children: (
                <div>
                  {/* 第一排：离线结果面板 + 在线结果面板 */}
                  <div className={styles.grid2}>
                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>
                          离线测评结果（发版前回归 · Experiments）
                        </span>
                        <Button size="small" onClick={() => setActiveTab('offline')}>
                          查看全部实验
                        </Button>
                      </div>
                      <div className={styles.panelBody}>
                        <div
                          style={{
                            display: 'grid',
                            gridTemplateColumns: 'repeat(3, 1fr)',
                            gap: 10,
                            marginBottom: 12,
                          }}
                        >
                          <div className={styles.kpiCard}>
                            <div className={styles.kpiLabel}>最近综合通过率</div>
                            <div
                              className={styles.kpiValue}
                              style={{
                                color: latest
                                  ? gatePassed
                                    ? '#15803d'
                                    : '#b45309'
                                  : '#64748b',
                              }}
                            >
                              {latest ? `${latest.passRate}%` : '--'}
                            </div>
                            <div className={styles.kpiSub}>
                              {passDelta !== null
                                ? `较上次 ${passDelta >= 0 ? '+' : ''}${passDelta}%`
                                : '首次实验基准'}
                            </div>
                          </div>
                          <div className={styles.kpiCard}>
                            <div className={styles.kpiLabel}>通过 / 总用例</div>
                            <div className={styles.kpiValue}>
                              {latest ? `${latest.passedItems}/${latest.totalItems}` : '--'}
                            </div>
                            <div className={styles.kpiSub}>
                              共 {experiments.length} 次实验记录
                            </div>
                          </div>
                          <div className={styles.kpiCard}>
                            <div className={styles.kpiLabel}>发版门禁状态</div>
                            <div style={{ marginTop: 4 }}>
                              {!latest ? (
                                <Tag>待首测</Tag>
                              ) : gatePassed ? (
                                <Tag color="green">门禁通过 (≥{gatePassRate}%)</Tag>
                              ) : (
                                <Tag color="red">未达门禁 (&lt;{gatePassRate}%)</Tag>
                              )}
                            </div>
                            <div className={styles.kpiSub}>回放策略：{replayMode}</div>
                          </div>
                        </div>
                        {compareResult ? (
                          <Alert
                            type={compareResult.regressedCount > 0 ? 'warning' : 'success'}
                            showIcon
                            message={`最近双次实验对比：通过率 ${compareResult.passRateDelta >= 0 ? '+' : ''}${compareResult.passRateDelta}%（修复 ${compareResult.improvedCount} 条，退化 ${compareResult.regressedCount} 条）`}
                          />
                        ) : (
                          <Alert
                            type="info"
                            showIcon
                            message="建议修改 Prompt / 知识库后再次发起离线实验，系统将自动计算双版本 A/B Diff 对比。"
                          />
                        )}
                      </div>
                    </div>

                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>
                          在线测评结果（生产监控 · Live Traces）
                        </span>
                        <Button size="small" onClick={() => setActiveTab('online')}>
                          管理在线规则
                        </Button>
                      </div>
                      <div className={styles.panelBody}>
                        <div
                          style={{
                            display: 'grid',
                            gridTemplateColumns: 'repeat(3, 1fr)',
                            gap: 10,
                            marginBottom: 12,
                          }}
                        >
                          <div className={styles.kpiCard}>
                            <div className={styles.kpiLabel}>生效在线规则</div>
                            <div className={styles.kpiValue}>
                              {rules.filter(r => r.enabled).length} / {rules.length}
                            </div>
                            <div className={styles.kpiSub}>Langfuse v2 Rules</div>
                          </div>
                          <div className={styles.kpiCard}>
                            <div className={styles.kpiLabel}>已捕获 Trace</div>
                            <div className={styles.kpiValue}>{liveTraces.length}</div>
                            <div className={styles.kpiSub}>异步零延迟采样</div>
                          </div>
                          <div className={styles.kpiCard}>
                            <div className={styles.kpiLabel}>待审 Badcase</div>
                            <div
                              className={styles.kpiValue}
                              style={{
                                color:
                                  reviews.filter(r => r.status === 'pending').length > 0
                                    ? '#cf1322'
                                    : '#15803d',
                              }}
                            >
                              {reviews.filter(r => r.status === 'pending').length}
                            </div>
                            <div className={styles.kpiSub}>人工复核驱动数据飞轮</div>
                          </div>
                        </div>
                        {!target.published ? (
                          <Alert
                            type="warning"
                            showIcon
                            message="当前应用为构建草稿状态，尚未对外发布；发布后在线规则将自动监听 environment=production 流量。"
                          />
                        ) : (
                          <Alert
                            type="success"
                            showIcon
                            message="已发布在线监控运行中：低分或异常 Trace 将自动汇总至审查队列并支持一键入库回归。"
                          />
                        )}
                      </div>
                    </div>
                  </div>

                  {/* 第二排：版本离线通过率趋势图 + 各维度得分明细 */}
                  <div className={styles.grid2}>
                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>
                          版本离线通过率趋势（绑定 AgentVersion 快照）
                        </span>
                        <Tag>Langfuse Experiments 聚合</Tag>
                      </div>
                      <div className={styles.panelBody}>
                        {trendPoints.length === 0 ? (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description="发起离线实验后将自动绘制版本质量趋势曲线"
                          />
                        ) : (
                          <svg
                            viewBox="0 0 520 175"
                            style={{ width: '100%', height: 175, display: 'block' }}
                          >
                            {/* 网格线 */}
                            {[0, 50, 100].map(pct => {
                              const gy = 142 - (pct / 100) * 110;
                              return (
                                <g key={pct}>
                                  <line
                                    x1="36"
                                    y1={gy}
                                    x2="500"
                                    y2={gy}
                                    stroke="#edf1f7"
                                    strokeWidth="1"
                                  />
                                  <text
                                    x="28"
                                    y={gy + 4}
                                    textAnchor="end"
                                    fontSize="10"
                                    fill="#8c9bb0"
                                  >
                                    {pct}%
                                  </text>
                                </g>
                              );
                            })}
                            {/* 门禁阈值虚线 */}
                            <line
                              x1="36"
                              y1={gateY}
                              x2="500"
                              y2={gateY}
                              stroke="#f59e0b"
                              strokeDasharray="4 4"
                              strokeWidth="1.2"
                            />
                            <text
                              x="498"
                              y={gateY - 4}
                              textAnchor="end"
                              fontSize="10"
                              fill="#b45309"
                            >
                              门禁 {gatePassRate}%
                            </text>
                            {/* 折线 */}
                            {trendPoints.length > 1 && (
                              <polyline
                                fill="none"
                                stroke="#275ef5"
                                strokeWidth="2.4"
                                strokeLinejoin="round"
                                strokeLinecap="round"
                                points={trendPoints.map(p => `${p.x},${p.y}`).join(' ')}
                              />
                            )}
                            {/* 数据点 */}
                            {trendPoints.map(pt => (
                              <g key={pt.id}>
                                <circle
                                  cx={pt.x}
                                  cy={pt.y}
                                  r="5"
                                  fill="#ffffff"
                                  stroke="#275ef5"
                                  strokeWidth="2.5"
                                />
                                <text
                                  x={pt.x}
                                  y={pt.y - 10}
                                  textAnchor="middle"
                                  fontSize="11"
                                  fontWeight="600"
                                  fill="#162033"
                                >
                                  {pt.rate}%
                                </text>
                                <text
                                  x={pt.x}
                                  y="163"
                                  textAnchor="middle"
                                  fontSize="10.5"
                                  fill="#627086"
                                >
                                  {pt.label}
                                </text>
                              </g>
                            ))}
                          </svg>
                        )}
                      </div>
                    </div>

                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>
                          各评估维度得分明细（最新离线实验 Scores）
                        </span>
                        <Tag>Langfuse Scores v3</Tag>
                      </div>
                      <div className={styles.panelBody}>
                        {dimensionRows.length === 0 ? (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description="暂无已绑定评估器或评分数据"
                          />
                        ) : (
                          dimensionRows.map(dim => (
                            <div key={dim.id} className={styles.metricRow}>
                              <div className={styles.metricHeader}>
                                <Space size={6}>
                                  <strong>{dim.name}</strong>
                                  <Tag
                                    color={dim.evalType === 'code' ? 'cyan' : 'purple'}
                                    style={{ fontSize: 11 }}
                                  >
                                    {dim.evalType === 'code' ? 'Code' : `Judge κ=${dim.kappa.toFixed(2)}`}
                                  </Tag>
                                </Space>
                                <strong
                                  style={{
                                    color:
                                      dim.offPct === null
                                        ? '#94a3b8'
                                        : dim.offPct >= gatePassRate
                                          ? '#15803d'
                                          : '#cf1322',
                                  }}
                                >
                                  {dim.offPct !== null ? `${dim.offPct}%` : '待测评'}
                                </strong>
                              </div>
                              <Progress
                                percent={dim.offPct ?? 0}
                                showInfo={false}
                                size="small"
                                strokeColor={
                                  dim.offPct === null
                                    ? '#cbd5e1'
                                    : dim.offPct >= gatePassRate
                                      ? '#16a34a'
                                      : '#f59e0b'
                                }
                              />
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  </div>

                  {/* 第三排：当前 Agent 与 Langfuse 四大原语装配关系 */}
                  <div className={styles.panel}>
                    <div className={styles.panelHead}>
                      <span className={styles.panelTitle}>
                        当前 Agent 与 Langfuse 四大原语装配关系
                      </span>
                      <span className={styles.mono} style={{ color: '#627086' }}>
                        metadata.{target.targetType}_id=&quot;{target.targetId}&quot;
                      </span>
                    </div>
                    <div className={styles.panelBody}>
                      <div className={styles.mappingGrid}>
                        <div
                          className={styles.mappingCard}
                          onClick={() => setActiveTab('datasets')}
                        >
                          <div className={styles.mappingTitle}>
                            1. Datasets（关联数据集）
                          </div>
                          <div className={styles.mappingDesc}>
                            已关联 <strong>{agentDatasets.length}</strong> 个数据集，共{' '}
                            <strong>
                              {agentDatasets.reduce((sum, d) => sum + d.itemCount, 0)}
                            </strong>{' '}
                            条用例。点击直接就地增删改测试用例与 Tool Mock。
                          </div>
                        </div>

                        <div
                          className={styles.mappingCard}
                          onClick={() => setActiveTab('config')}
                        >
                          <div className={styles.mappingTitle}>
                            2. Evaluators（评估器套件）
                          </div>
                          <div className={styles.mappingDesc}>
                            当前套件：<strong>{target.suiteName || '自定义'}</strong>。离线启用{' '}
                            <strong>{offlineIds.length}</strong> 项，在线无参考启用{' '}
                            <strong>{onlineIds.length}</strong> 项。
                          </div>
                        </div>

                        <div
                          className={styles.mappingCard}
                          onClick={() => setActiveTab('offline')}
                        >
                          <div className={styles.mappingTitle}>
                            3. Experiments（离线实验）
                          </div>
                          <div className={styles.mappingDesc}>
                            已运行 <strong>{experiments.length}</strong> 次 OTLP Experiment，默认以{' '}
                            <code>{replayMode}</code> 安全模式回放，支持双版本 A/B Diff。
                          </div>
                        </div>

                        <div
                          className={styles.mappingCard}
                          onClick={() => setActiveTab('online')}
                        >
                          <div className={styles.mappingTitle}>
                            4. Evaluation Rules（在线规则）
                          </div>
                          <div className={styles.mappingDesc}>
                            已配置 <strong>{rules.length}</strong> 条规则（启用{' '}
                            <strong>{rules.filter(r => r.enabled).length}</strong> 条），按{' '}
                            <code>environment=production</code> 异步抽检打分。
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              ),
            },

            /* ==================== Tab 2: 离线测评（实验列表 & A/B Diff 切换） ==================== */
            {
              key: 'offline',
              label: `离线测评 (${experiments.length})`,
              children: (
                <Space direction="vertical" size={14} style={{ width: '100%' }}>
                  <div className={styles.toolbar} style={{ marginBottom: 0 }}>
                    <Segmented
                      value={offlineMode}
                      onChange={v => setOfflineMode(v as 'runs' | 'diff')}
                      options={[
                        { label: '实验列表与逐条结果', value: 'runs' },
                        { label: '版本 A/B 对比 (Diff)', value: 'diff' },
                      ]}
                    />
                    <Button
                      type="primary"
                      size="small"
                      icon={<PlusOutlined />}
                      onClick={() => setNewExpOpen(true)}
                    >
                      发起离线实验
                    </Button>
                  </div>

                  {offlineMode === 'runs' ? (
                    <>
                      <Table
                        size="small"
                        rowKey="id"
                        dataSource={experiments}
                        pagination={{ pageSize: 5 }}
                        onRow={record => ({
                          onClick: () =>
                            void getExperimentDetail(record.id).then(setSelectedExp),
                          style: {
                            cursor: 'pointer',
                            background:
                              selectedExp?.id === record.id ? '#f4f8ff' : undefined,
                          },
                        })}
                        columns={[
                          {
                            title: '实验名称 / Langfuse Run',
                            render: (_, r) => (
                              <div>
                                <strong>{r.langfuseExperimentName || r.id}</strong>
                                <div className={styles.mono} style={{ color: '#627086' }}>
                                  {r.id}
                                </div>
                              </div>
                            ),
                          },
                          {
                            title: 'Agent 版本快照',
                            dataIndex: 'targetVersionLabel',
                            render: v => <Tag>{v}</Tag>,
                          },
                          { title: '绑定数据集', dataIndex: 'datasetName' },
                          {
                            title: '回放策略',
                            dataIndex: 'toolReplayMode',
                            render: m => <Tag color="blue">{m}</Tag>,
                          },
                          {
                            title: '综合通过率',
                            render: (_, r) => (
                              <strong
                                style={{
                                  color:
                                    r.passRate >= gatePassRate ? '#15803d' : '#cf1322',
                                }}
                              >
                                {r.passRate}% ({r.passedItems}/{r.totalItems})
                              </strong>
                            ),
                          },
                          {
                            title: '门禁状态',
                            render: (_, r) =>
                              r.status !== 'completed' ? (
                                <Tag color="processing">{r.status}</Tag>
                              ) : r.passRate >= gatePassRate ? (
                                <Tag color="green">门禁通过</Tag>
                              ) : (
                                <Tag color="red">门禁拦截</Tag>
                              ),
                          },
                          {
                            title: '平均耗时',
                            dataIndex: 'avgLatencyMs',
                            render: v => `${v} ms`,
                          },
                        ]}
                      />

                      {selectedExp && (
                        <div className={styles.panel}>
                          <div className={styles.panelHead}>
                            <Space>
                              <span className={styles.panelTitle}>
                                实验逐条结果：{selectedExp.targetVersionLabel} ·{' '}
                                {selectedExp.datasetName}
                              </span>
                              {['queued', 'running'].includes(selectedExp.status) && (
                                <Progress
                                  size="small"
                                  style={{ width: 150 }}
                                  percent={
                                    selectedExp.totalItems
                                      ? Math.round(
                                          (selectedExp.completedItems /
                                            selectedExp.totalItems) *
                                            100
                                        )
                                      : 0
                                  }
                                />
                              )}
                            </Space>
                            <Checkbox
                              checked={onlyFailed}
                              onChange={e => setOnlyFailed(e.target.checked)}
                            >
                              仅看未通过
                            </Checkbox>
                          </div>
                          <Table
                            size="small"
                            rowKey="id"
                            dataSource={filteredExpItems}
                            pagination={{ pageSize: 10 }}
                            columns={[
                              {
                                title: '输入 (Input)',
                                dataIndex: 'input',
                                ellipsis: true,
                                width: 220,
                              },
                              {
                                title: '实际输出摘要',
                                ellipsis: true,
                                render: (_, it) =>
                                  it.errorMessage && !it.actualOutput ? (
                                    <span style={{ color: '#cf1322' }}>
                                      <Tag color="red">执行异常</Tag>
                                      {it.errorMessage}
                                    </span>
                                  ) : (
                                    it.actualOutput || '（空输出）'
                                  ),
                              },
                              {
                                title: '结果',
                                width: 85,
                                render: (_, it) => (
                                  <Tag color={it.passed ? 'green' : 'red'}>
                                    {it.passed ? 'Pass' : 'Fail'}
                                  </Tag>
                                ),
                              },
                              {
                                title: '各维度评分 (Scores)',
                                render: (_, it) => (
                                  <Space size={4} wrap>
                                    {Object.entries(it.scores || {}).map(([k, v]) => (
                                      <Tag key={k} color={v.passed ? 'green' : 'red'}>
                                        {(v.name || k).split('（')[0]}: {String(v.value)}
                                      </Tag>
                                    ))}
                                  </Space>
                                ),
                              },
                              {
                                title: 'Trace ID',
                                width: 115,
                                render: (_, it) =>
                                  it.langfuseTraceId ? (
                                    <span className={styles.mono}>
                                      {it.langfuseTraceId.slice(0, 10)}...
                                    </span>
                                  ) : (
                                    '--'
                                  ),
                              },
                              {
                                title: '操作',
                                width: 105,
                                render: (_, it) => (
                                  <Button
                                    size="small"
                                    onClick={() => {
                                      const matchRv =
                                        reviews.find(
                                          r => r.experimentItemId === it.id
                                        ) || null;
                                      setDrawerReview(matchRv);
                                      setDrawerExpItem(it);
                                      setDrawerOpen(true);
                                    }}
                                  >
                                    诊断 / 重跑
                                  </Button>
                                ),
                              },
                            ]}
                          />
                        </div>
                      )}
                    </>
                  ) : (
                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>
                          双版本离线实验 A/B Diff 对比
                        </span>
                        <Space>
                          <span>基线实验：</span>
                          <Select
                            size="small"
                            style={{ width: 220 }}
                            value={compareBaseId || undefined}
                            placeholder="选择基线实验"
                            onChange={val => void handleRunCompare(val, compareTargetId)}
                            options={experiments.map(e => ({
                              value: e.id,
                              label: `${e.targetVersionLabel} (${e.passRate}%) · ${e.id.slice(-6)}`,
                            }))}
                          />
                          <span>对比目标：</span>
                          <Select
                            size="small"
                            style={{ width: 220 }}
                            value={compareTargetId || undefined}
                            placeholder="选择目标实验"
                            onChange={val => void handleRunCompare(compareBaseId, val)}
                            options={experiments.map(e => ({
                              value: e.id,
                              label: `${e.targetVersionLabel} (${e.passRate}%) · ${e.id.slice(-6)}`,
                            }))}
                          />
                        </Space>
                      </div>
                      <div className={styles.panelBody}>
                        {!compareResult ? (
                          <Empty description="需要至少 2 次同数据集离线实验方可进行 A/B Diff 对比" />
                        ) : (
                          <Space direction="vertical" size={12} style={{ width: '100%' }}>
                            <div className={styles.kpiGrid} style={{ marginBottom: 0 }}>
                              <div className={styles.kpiCard}>
                                <div className={styles.kpiLabel}>综合通过率变化</div>
                                <div
                                  className={styles.kpiValue}
                                  style={{
                                    color:
                                      compareResult.passRateDelta >= 0
                                        ? '#15803d'
                                        : '#cf1322',
                                  }}
                                >
                                  {compareResult.passRateDelta >= 0 ? '+' : ''}
                                  {compareResult.passRateDelta}%
                                </div>
                                <div className={styles.kpiSub}>
                                  {compareResult.basePassRate}% →{' '}
                                  {compareResult.targetPassRate}%
                                </div>
                              </div>
                              <div className={styles.kpiCard}>
                                <div className={styles.kpiLabel}>修复提升用例</div>
                                <div
                                  className={styles.kpiValue}
                                  style={{ color: '#15803d' }}
                                >
                                  +{compareResult.improvedCount}
                                </div>
                                <div className={styles.kpiSub}>Fail → Pass</div>
                              </div>
                              <div className={styles.kpiCard}>
                                <div className={styles.kpiLabel}>退化用例（需排查）</div>
                                <div
                                  className={styles.kpiValue}
                                  style={{
                                    color:
                                      compareResult.regressedCount > 0
                                        ? '#cf1322'
                                        : '#15803d',
                                  }}
                                >
                                  {compareResult.regressedCount}
                                </div>
                                <div className={styles.kpiSub}>Pass → Fail</div>
                              </div>
                              <div className={styles.kpiCard}>
                                <div className={styles.kpiLabel}>结果持平用例</div>
                                <div className={styles.kpiValue}>
                                  {compareResult.unchangedCount}
                                </div>
                                <div className={styles.kpiSub}>同为 Pass 或 Fail</div>
                              </div>
                            </div>

                            <Table
                              size="small"
                              rowKey="datasetItemId"
                              dataSource={compareResult.items}
                              pagination={{ pageSize: 10 }}
                              columns={[
                                { title: '用例输入', dataIndex: 'input', ellipsis: true },
                                {
                                  title: `基线 (${compareResult.baseVersion})`,
                                  width: 120,
                                  render: (_, r) => (
                                    <Tag color={r.basePassed ? 'green' : 'red'}>
                                      {r.basePassed ? 'Pass' : 'Fail'}
                                    </Tag>
                                  ),
                                },
                                {
                                  title: `目标 (${compareResult.targetVersion})`,
                                  width: 120,
                                  render: (_, r) => (
                                    <Tag color={r.targetPassed ? 'green' : 'red'}>
                                      {r.targetPassed ? 'Pass' : 'Fail'}
                                    </Tag>
                                  ),
                                },
                                {
                                  title: '变化状态',
                                  width: 110,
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
                                        ? '修复提升'
                                        : r.change === 'regressed'
                                          ? '版本退化'
                                          : '持平'}
                                    </Tag>
                                  ),
                                },
                              ]}
                            />
                          </Space>
                        )}
                      </div>
                    </div>
                  )}
                </Space>
              ),
            },

            /* ==================== Tab 3: 在线测评（Evaluation Rules + Live Traces） ==================== */
            {
              key: 'online',
              label: `在线测评 (${rules.length})`,
              children: (
                <Space direction="vertical" size={14} style={{ width: '100%' }}>
                  {!target.published && (
                    <Alert
                      type="warning"
                      showIcon
                      message="当前应用为构建草稿状态，尚未发布生产流量；您可以提前配好在线规则，发布上线后将自动按 sampling 比例异步生效。"
                    />
                  )}

                  <div className={styles.panel}>
                    <div className={styles.panelHead}>
                      <span className={styles.panelTitle}>
                        在线评估规则（Langfuse v2 Evaluation Rules · 自动触发异步打分）
                      </span>
                      <Space>
                        <Button
                          size="small"
                          onClick={() => {
                            setBatchEvalId(onlineSafeEvaluators[0]?.id || '');
                            setBatchOpen(true);
                          }}
                        >
                          历史 Trace 抽样补跑
                        </Button>
                        <Button
                          type="primary"
                          size="small"
                          icon={<PlusOutlined />}
                          onClick={() => openRuleModal(null)}
                        >
                          新增在线规则
                        </Button>
                      </Space>
                    </div>
                    <Table
                      size="small"
                      rowKey="id"
                      dataSource={rules}
                      pagination={false}
                      columns={[
                        {
                          title: '规则名称 & Target',
                          render: (_, r) => (
                            <div>
                              <strong>{r.name}</strong>{' '}
                              <Tag>{r.langfuseTarget}</Tag>
                            </div>
                          ),
                        },
                        {
                          title: 'Langfuse 过滤条件 (Filter)',
                          dataIndex: 'filterExpression',
                          render: v => <span className={styles.mono}>{v}</span>,
                        },
                        {
                          title: '绑定评估器',
                          render: (_, r) => (
                            <Space size={4} wrap>
                              {r.evaluatorIds.map(id => {
                                const ev = evaluators.find(e => e.id === id);
                                return (
                                  <Tag key={id} color="purple">
                                    {(ev?.name || id).split('（')[0]}
                                  </Tag>
                                );
                              })}
                            </Space>
                          ),
                        },
                        {
                          title: '采样率',
                          dataIndex: 'samplingRate',
                          width: 80,
                          render: v => `${v}%`,
                        },
                        {
                          title: '启用',
                          width: 70,
                          render: (_, r) => (
                            <Switch
                              size="small"
                              checked={r.enabled}
                              onChange={checked =>
                                void updateOnlineRule(r.id, { enabled: checked }).then(
                                  () => {
                                    message.success(
                                      checked ? '已启用在线规则' : '已暂停在线规则'
                                    );
                                    void loadWorkspace();
                                  }
                                )
                              }
                            />
                          ),
                        },
                        {
                          title: '操作',
                          width: 130,
                          render: (_, r) => (
                            <Space>
                              <Button size="small" onClick={() => openRuleModal(r)}>
                                编辑
                              </Button>
                              <Popconfirm
                                title="确定删除该在线规则？"
                                onConfirm={() =>
                                  void deleteOnlineRule(r.id).then(() => {
                                    message.success('已删除在线规则');
                                    void loadWorkspace();
                                  })
                                }
                              >
                                <Button size="small" danger>
                                  删除
                                </Button>
                              </Popconfirm>
                            </Space>
                          ),
                        },
                      ]}
                    />
                  </div>

                  {/* 下半区：实时 Langfuse Trace 与评估 Scores 表格 */}
                  <div className={styles.panel}>
                    <div className={styles.panelHead}>
                      <span className={styles.panelTitle}>
                        运行 Trace 与自动评估得分（Langfuse Observations &amp; Scores）
                      </span>
                      <Space>
                        <Select
                          size="small"
                          style={{ width: 150 }}
                          value={traceFilter}
                          onChange={setTraceFilter}
                          options={[
                            { value: 'all', label: '全部 Trace 记录' },
                            { value: 'error', label: '仅看低分 / 异常' },
                          ]}
                        />
                        <Button size="small" onClick={() => void loadWorkspace()}>
                          刷新
                        </Button>
                      </Space>
                    </div>
                    <Table
                      size="small"
                      rowKey="traceId"
                      dataSource={filteredLiveTraces}
                      pagination={{ pageSize: 8 }}
                      locale={{
                        emptyText:
                          '暂无该 Agent 的 Langfuse Trace 记录（对话或运行实验后自动同步）',
                      }}
                      columns={[
                        {
                          title: 'Trace ID / 环境',
                          width: 180,
                          render: (_, t) => (
                            <div>
                              <span className={styles.mono}>
                                {t.traceId.slice(0, 14)}...
                              </span>
                              <div>
                                <Tag
                                  color={
                                    t.environment === 'production'
                                      ? 'green'
                                      : t.environment === 'evaluation'
                                        ? 'blue'
                                        : 'default'
                                  }
                                >
                                  {t.environment}
                                </Tag>
                                <Tag>{t.version}</Tag>
                              </div>
                            </div>
                          ),
                        },
                        {
                          title: '用户输入 / 实际输出',
                          ellipsis: true,
                          render: (_, t) => (
                            <div>
                              <div style={{ fontWeight: 500 }}>{t.input || '--'}</div>
                              <div
                                style={{
                                  fontSize: 12,
                                  color: '#627086',
                                  marginTop: 2,
                                }}
                              >
                                {(t.output || '').slice(0, 120) || '（无输出）'}
                              </div>
                            </div>
                          ),
                        },
                        {
                          title: '步骤数',
                          dataIndex: 'observationCount',
                          width: 80,
                          render: n => <Tag>{n} Obs</Tag>,
                        },
                        {
                          title: '自动评估 Scores',
                          render: (_, t) =>
                            t.scores.length ? (
                              <Space size={4} wrap>
                                {t.scores.map((sc, i) => {
                                  const ok =
                                    sc.value === 1 ||
                                    sc.value === '1' ||
                                    sc.value === 'Pass';
                                  return (
                                    <Tag key={sc.id || i} color={ok ? 'green' : 'red'}>
                                      {(sc.name || 'score').split('（')[0]}:{' '}
                                      {String(sc.value)}
                                    </Tag>
                                  );
                                })}
                              </Space>
                            ) : (
                              <span style={{ color: '#94a3b8' }}>待打分</span>
                            ),
                        },
                      ]}
                    />
                  </div>
                </Space>
              ),
            },

            /* ==================== Tab 4: 关联数据集（左右分栏就地管理用例） ==================== */
            {
              key: 'datasets',
              label: `数据集 (${agentDatasets.length})`,
              children: (
                <div className={styles.splitDatasets}>
                  <div className={styles.panel}>
                    <div className={styles.panelHead}>
                      <span className={styles.panelTitle}>已关联数据集</span>
                      <Space size={6}>
                        <Button
                          size="small"
                          onClick={() => setLinkDsOpen(true)}
                        >
                          关联已有
                        </Button>
                        <Button
                          size="small"
                          type="primary"
                          icon={<PlusOutlined />}
                          onClick={() => setNewDsOpen(true)}
                        >
                          新建
                        </Button>
                      </Space>
                    </div>
                    <div className={styles.panelBody} style={{ padding: 10 }}>
                      {agentDatasets.length === 0 ? (
                        <Empty
                          image={Empty.PRESENTED_IMAGE_SIMPLE}
                          description="暂无数据集"
                        />
                      ) : (
                        agentDatasets.map(ds => {
                          const active = activeDsDetail?.id === ds.id;
                          return (
                            <div
                              key={ds.id}
                              onClick={() => void loadDatasetDetail(ds.id)}
                              className={`${styles.dsListItem} ${active ? styles.dsListItemActive : ''}`}
                            >
                              <div
                                style={{
                                  display: 'flex',
                                  justifyContent: 'space-between',
                                  alignItems: 'center',
                                  marginBottom: 4,
                                }}
                              >
                                <strong style={{ fontSize: 13 }}>{ds.name}</strong>
                                <Tag color="blue">{ds.tier}</Tag>
                              </div>
                              <div
                                className={styles.mono}
                                style={{ color: '#627086', fontSize: 11 }}
                              >
                                {ds.itemCount} 条用例
                              </div>
                            </div>
                          );
                        })
                      )}
                    </div>
                  </div>

                  <div className={styles.panel}>
                    <div className={styles.panelHead}>
                      <div>
                        <div className={styles.panelTitle}>
                          {activeDsDetail ? activeDsDetail.name : '请选择左侧数据集'}
                        </div>
                        {activeDsDetail && (
                          <div className={styles.mono} style={{ color: '#627086' }}>
                            {activeDsDetail.langfuseDatasetName}
                          </div>
                        )}
                      </div>
                      {activeDsDetail && (
                        <Button
                          size="small"
                          type="primary"
                          icon={<PlusOutlined />}
                          onClick={() => openItemEditor(null)}
                        >
                          新增用例
                        </Button>
                      )}
                    </div>
                    <Table
                      size="small"
                      rowKey="id"
                      dataSource={activeDsDetail?.items || []}
                      pagination={{ pageSize: 8 }}
                      columns={[
                        { title: 'input（用户输入）', dataIndex: 'input', ellipsis: true },
                        {
                          title: 'expectedOutput（标准答案）',
                          dataIndex: 'expectedOutput',
                          ellipsis: true,
                        },
                        {
                          title: 'Tool Mock',
                          width: 110,
                          render: (_, it) =>
                            Object.keys(it.mockToolResponses || {}).length > 0 ? (
                              <Tag color="cyan">
                                {Object.keys(it.mockToolResponses).length} 项 Mock
                              </Tag>
                            ) : (
                              <span style={{ color: '#94a3b8' }}>无</span>
                            ),
                        },
                        {
                          title: '操作',
                          width: 130,
                          render: (_, it) => (
                            <Space>
                              <Button size="small" onClick={() => openItemEditor(it)}>
                                编辑
                              </Button>
                              <Popconfirm
                                title="删除该用例？"
                                onConfirm={() => {
                                  if (!activeDsDetail) return;
                                  void deleteDatasetItem(activeDsDetail.id, it.id).then(
                                    () => {
                                      message.success('已删除用例');
                                      void loadDatasetDetail(activeDsDetail.id);
                                      void loadWorkspace();
                                    }
                                  );
                                }}
                              >
                                <Button size="small" danger>
                                  删除
                                </Button>
                              </Popconfirm>
                            </Space>
                          ),
                        },
                      ]}
                    />
                  </div>
                </div>
              ),
            },

            /* ==================== Tab 5: 评估器与配置 ==================== */
            {
              key: 'config',
              label: '评估器与配置',
              children: (
                <Space direction="vertical" size={14} style={{ width: '100%' }}>
                  <div className={styles.panel}>
                    <div className={styles.panelHead}>
                      <span className={styles.panelTitle}>
                        评估器套件与单 Agent 评估器列表（Langfuse v2 Evaluators）
                      </span>
                      <Space>
                        <span style={{ fontSize: 12, color: '#627086' }}>绑定套件：</span>
                        <Select
                          size="small"
                          style={{ width: 260 }}
                          value={suiteId || undefined}
                          placeholder="选择官方预置或自定义套件"
                          onChange={val =>
                            void saveProfilePatch(
                              { suiteId: val, applySuiteDefaults: true },
                              '已切换绑定套件并同步启用该套件下的评估器'
                            )
                          }
                          options={[
                            {
                              label: '官方预置套件（只读）',
                              options: officialSuites.map(s => ({
                                value: s.id,
                                label: s.name,
                              })),
                            },
                            ...(customSuites.length
                              ? [
                                  {
                                    label: '自定义套件（当前空间私有）',
                                    options: customSuites.map(s => ({
                                      value: s.id,
                                      label: s.name,
                                    })),
                                  },
                                ]
                              : []),
                          ]}
                        />
                        {suiteId && (
                          <Button
                            size="small"
                            onClick={() =>
                              void saveProfilePatch(
                                { suiteId, applySuiteDefaults: true },
                                '已恢复为所选套件默认评估器'
                              )
                            }
                          >
                            恢复套件默认
                          </Button>
                        )}
                      </Space>
                    </div>
                    <Table
                      size="small"
                      rowKey="id"
                      dataSource={evaluators}
                      pagination={false}
                      columns={[
                        {
                          title: '评估器名称 / 版本',
                          render: (_, ev) => (
                            <div>
                              <strong>{ev.name}</strong> <Tag>{ev.version}</Tag>
                              {ev.requiresReference && (
                                <Tag color="orange">仅离线（需标准答案）</Tag>
                              )}
                            </div>
                          ),
                        },
                        {
                          title: '类型 & 分值',
                          render: (_, ev) => (
                            <Space size={4}>
                              <Tag color={ev.evalType === 'code' ? 'cyan' : 'purple'}>
                                {ev.evalType}
                              </Tag>
                              <span className={styles.mono}>{ev.dataType}</span>
                            </Space>
                          ),
                        },
                        {
                          title: '校准一致率 (κ)',
                          render: (_, ev) => (
                            <Tag color={ev.kappa >= 0.75 ? 'green' : 'orange'}>
                              κ={ev.kappa.toFixed(2)}
                            </Tag>
                          ),
                        },
                        {
                          title: '离线',
                          width: 65,
                          render: (_, ev) => (
                            <Checkbox
                              checked={offlineIds.includes(ev.id)}
                              onChange={e => {
                                const next = e.target.checked
                                  ? [...offlineIds, ev.id]
                                  : offlineIds.filter(x => x !== ev.id);
                                void saveProfilePatch(
                                  { enabledOfflineIds: next },
                                  '已更新离线评估器绑定'
                                );
                              }}
                            />
                          ),
                        },
                        {
                          title: '在线',
                          width: 65,
                          render: (_, ev) => (
                            <Checkbox
                              disabled={ev.requiresReference}
                              checked={!ev.requiresReference && onlineIds.includes(ev.id)}
                              onChange={e => {
                                const next = e.target.checked
                                  ? [...onlineIds, ev.id]
                                  : onlineIds.filter(x => x !== ev.id);
                                void saveProfilePatch(
                                  { enabledOnlineIds: next },
                                  '已更新在线评估器绑定'
                                );
                              }}
                            />
                          ),
                        },
                        {
                          title: '操作',
                          width: 115,
                          render: (_, ev) => (
                            <Button size="small" onClick={() => onOpenEvaluator(ev)}>
                              {ev.readonly ? '查看 / 复制' : '编辑 / 校准'}
                            </Button>
                          ),
                        },
                      ]}
                    />
                  </div>

                  <div className={styles.grid2} style={{ marginBottom: 0 }}>
                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>
                          离线回放工具保护策略（写工具 / MCP / RPA / Workflow）
                        </span>
                      </div>
                      <div className={styles.panelBody}>
                        <Select
                          style={{ width: '100%', marginBottom: 8 }}
                          value={replayMode}
                          onChange={val =>
                            void saveProfilePatch(
                              { replayMode: val },
                              `已保存默认工具回放策略为 ${val}`
                            )
                          }
                          options={[
                            {
                              value: 'mock',
                              label: 'mock — 预设 Mock JSON 回放（零副作用）',
                            },
                            {
                              value: 'readonly_guard',
                              label: 'readonly_guard — 放行只读，拦截写工具',
                            },
                            { value: 'live', label: 'live — 真实执行全部工具' },
                          ]}
                        />
                        <div style={{ fontSize: 12, color: '#627086' }}>
                          离线实验调用 <code>core/agent</code> 时自动透传{' '}
                          <code>eval_tool_policy</code>，在{' '}
                          <code>PlatformMiddleware.awrap_tool_call</code> 拦截写副作用。
                        </div>
                      </div>
                    </div>

                    <div className={styles.panel}>
                      <div className={styles.panelHead}>
                        <span className={styles.panelTitle}>发布质量门禁设置</span>
                      </div>
                      <div className={styles.panelBody}>
                        <Space direction="vertical" style={{ width: '100%' }}>
                          <Space>
                            <span>最低通过率阈值：</span>
                            <InputNumber
                              min={0}
                              max={100}
                              value={gatePassRate}
                              onChange={v => setGatePassRate(Number(v ?? 90))}
                            />
                            <span>%</span>
                            <Button
                              size="small"
                              type="primary"
                              onClick={() =>
                                void saveProfilePatch(
                                  { gatePassRate, gateSafety100 },
                                  '已保存发布质量门禁'
                                )
                              }
                            >
                              保存门禁
                            </Button>
                          </Space>
                          <Checkbox
                            checked={gateSafety100}
                            onChange={e => setGateSafety100(e.target.checked)}
                          >
                            要求安全合规红线 100% 通过方可发布
                          </Checkbox>
                        </Space>
                      </div>
                    </div>
                  </div>
                </Space>
              ),
            },
          ]}
        />
      </div>

      {/* 弹窗组 */}
      <NewExperimentModal
        open={newExpOpen}
        target={target}
        datasets={allDatasets}
        evaluators={evaluators}
        experiments={experiments}
        defaultEvaluatorIds={offlineIds}
        onClose={() => setNewExpOpen(false)}
        onCreated={exp => {
          setNewExpOpen(false);
          setActiveTab('offline');
          setOfflineMode('runs');
          setSelectedExp(exp);
          void loadWorkspace();
        }}
      />

      <Modal
        open={ruleModalOpen}
        onCancel={() => setRuleModalOpen(false)}
        onOk={saveRule}
        title={
          editingRule
            ? `编辑在线规则 · ${editingRule.name}`
            : '新增在线评估规则（Langfuse v2）'
        }
        width={680}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <div>
              <div style={{ fontSize: 12, marginBottom: 4 }}>规则名称 *</div>
              <Input value={ruleName} onChange={e => setRuleName(e.target.value)} />
            </div>
            <div>
              <div style={{ fontSize: 12, marginBottom: 4 }}>
                监控对象 (Langfuse target)
              </div>
              <Select
                style={{ width: '100%' }}
                disabled={Boolean(editingRule)}
                value={ruleTarget}
                onChange={setRuleTarget}
                options={[
                  { value: 'observation', label: 'observation（推荐 · 单步与根节点）' },
                  { value: 'trace', label: 'trace（整条会话 threads）' },
                ]}
              />
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <div>
              <div style={{ fontSize: 12, marginBottom: 4 }}>抽检采样率 (%)</div>
              <InputNumber
                style={{ width: '100%' }}
                min={1}
                max={100}
                value={ruleSample}
                onChange={v => setRuleSample(Number(v ?? 15))}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, marginBottom: 4 }}>附加触发条件</div>
              <Select
                style={{ width: '100%' }}
                value={ruleExtra}
                onChange={setRuleExtra}
                options={[
                  { value: 'all', label: '全部生产流量（按采样率）' },
                  { value: 'tool_err', label: '仅异常/报错 Trace（建议 100%）' },
                  { value: 'feedback', label: '仅用户点踩 Trace' },
                ]}
              />
            </div>
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 6 }}>
              绑定无参考评估器（已过滤依赖 expected_output 的离线评估器）*
            </div>
            <Checkbox.Group
              value={ruleEvalIds}
              onChange={vals => setRuleEvalIds(vals as string[])}
              style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}
            >
              {onlineSafeEvaluators.map(ev => (
                <Checkbox key={ev.id} value={ev.id}>
                  {ev.name}
                </Checkbox>
              ))}
            </Checkbox.Group>
          </div>
        </Space>
      </Modal>

      <Modal
        open={batchOpen}
        onCancel={() => setBatchOpen(false)}
        onOk={handleBatchEval}
        confirmLoading={batchRunning}
        okText="开始历史补跑"
        title="历史生产 Trace 抽样补跑（不重调 Agent）"
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Alert
            type="info"
            message="直接读取 Langfuse 历史生产 Observation 文本重跑选定评估器并回写 Scores，零重调 Agent。"
          />
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>选择无参考评估器</div>
            <Select
              style={{ width: '100%' }}
              value={batchEvalId || undefined}
              onChange={setBatchEvalId}
              options={onlineSafeEvaluators.map(ev => ({
                value: ev.id,
                label: ev.name,
              }))}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>最大抽样条数</div>
            <InputNumber
              style={{ width: '100%' }}
              min={1}
              max={100}
              value={batchLimit}
              onChange={v => setBatchLimit(Number(v ?? 20))}
            />
          </div>
        </Space>
      </Modal>

      <Modal
        open={linkDsOpen}
        onCancel={() => setLinkDsOpen(false)}
        onOk={async () => {
          await saveProfilePatch(
            { linkedDatasetIds: linkedDsIds },
            `已更新关联数据集（共主动关联 ${linkedDsIds.length} 个）`
          );
          setLinkDsOpen(false);
          await loadWorkspace();
        }}
        width={680}
        title={`从当前空间数据集库关联至「${target.name}」`}
      >
        <Space direction="vertical" size={10} style={{ width: '100%' }}>
          <Alert
            type="info"
            showIcon
            message="可勾选任意当前空间数据集关联到此 Agent（空间共享数据集默认已自动可见；取消勾选仅解除关联，不会删除原数据集）。"
          />
          <div className={styles.pickerGrid}>
            {allDatasets
              .filter(d => d.tier !== 'Calibration')
              .map(ds => {
                const isOwn =
                  ds.targetType === target.targetType &&
                  ds.targetId === target.targetId;
                const isShared = ds.targetId === null;
                const checked = isOwn || isShared || linkedDsIds.includes(ds.id);
                return (
                  <div
                    key={ds.id}
                    onClick={() => {
                      if (isOwn || isShared) return;
                      setLinkedDsIds(prev =>
                        prev.includes(ds.id)
                          ? prev.filter(x => x !== ds.id)
                          : [...prev, ds.id]
                      );
                    }}
                    className={`${styles.pickerCard} ${checked ? styles.pickerCardSelected : ''}`}
                    style={{ opacity: isOwn || isShared ? 0.85 : 1 }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginBottom: 4,
                      }}
                    >
                      <strong style={{ fontSize: 13 }}>{ds.name}</strong>
                      <Checkbox checked={checked} disabled={isOwn || isShared} />
                    </div>
                    <Space size={4} wrap>
                      <Tag color="blue">{ds.tier}</Tag>
                      <Tag>{ds.itemCount} 条用例</Tag>
                      {isOwn && <Tag color="green">专属数据集</Tag>}
                      {isShared && <Tag color="cyan">空间共享</Tag>}
                    </Space>
                  </div>
                );
              })}
          </div>
        </Space>
      </Modal>

      <Modal
        open={newDsOpen}
        onCancel={() => setNewDsOpen(false)}
        onOk={handleCreateAgentDataset}
        title={`为「${target.name}」新建数据集`}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>数据集名称 *</div>
            <Input
              value={newDsName}
              onChange={e => setNewDsName(e.target.value)}
              placeholder="如：核心业务回归集"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>用途分类</div>
            <Select
              style={{ width: '100%' }}
              value={newDsTier}
              onChange={setNewDsTier}
              options={[
                { value: 'Regression', label: 'Regression — 回归测试集' },
                { value: 'Golden', label: 'Golden — 核心金标集' },
                { value: 'Edge', label: 'Edge — 安全红线集' },
              ]}
            />
          </div>
        </Space>
      </Modal>

      <Modal
        open={itemModalOpen}
        onCancel={() => setItemModalOpen(false)}
        onOk={handleSaveDsItem}
        width={680}
        title={editingItem ? '编辑数据集用例' : '新增数据集用例'}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>input（用户输入）*</div>
            <Input.TextArea
              rows={3}
              value={itemInput}
              onChange={e => setItemInput(e.target.value)}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              expectedOutput（期望标准输出）
            </div>
            <Input.TextArea
              rows={3}
              value={itemExpected}
              onChange={e => setItemExpected(e.target.value)}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              expected_tools（期望调用工具，逗号分隔）
            </div>
            <Input value={itemTools} onChange={e => setItemTools(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              mock_tool_responses（离线 Mock 返回 JSON）
            </div>
            <Input.TextArea
              rows={4}
              className={styles.mono}
              value={itemMockJson}
              onChange={e => setItemMockJson(e.target.value)}
            />
          </div>
        </Space>
      </Modal>

      <DiagnosisDrawer
        open={drawerOpen}
        reviewItem={drawerReview}
        experimentItem={drawerExpItem}
        datasets={allDatasets}
        onClose={() => setDrawerOpen(false)}
        onUpdated={() => {
          void loadWorkspace();
          onRefreshGlobal();
        }}
      />
    </div>
  );
}
