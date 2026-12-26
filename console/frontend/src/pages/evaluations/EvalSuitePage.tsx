import { useCallback, useEffect, useMemo, useState, type ReactElement } from 'react';
import {
  Button,
  Checkbox,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Progress,
  Segmented,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Tooltip,
  message,
} from 'antd';
import {
  AppstoreAddOutlined,
  CheckCircleOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  PushpinFilled,
  PushpinOutlined,
  SettingOutlined,
  UploadOutlined,
} from '@ant-design/icons';
import {
  cloneDatasetSample,
  createCombo,
  createDataset,
  createDatasetItem,
  deleteCombo,
  deleteDataset,
  deleteDatasetItem,
  deleteEvaluator,
  getDatasetDetail,
  getJudgeModels,
  getTargetsCatalog,
  importDatasetItems,
  listCombos,
  listDatasets,
  listEvaluators,
  updateCombo,
  updateDataset,
  updateDatasetItem,
  updateEvaluator,
  type EvalDataset,
  type EvalDatasetCombo,
  type EvalDatasetItem,
  type EvalEvaluator,
  type EvalJudgeModel,
  type EvalTargetItem,
} from '@/services/evaluations';
import EvaluatorModal from './components/EvaluatorModal';
import styles from './index.module.scss';

const KIND_META: Record<string, { label: string; color: string }> = {
  benchmark: { label: '基础测试集', color: 'geekblue' },
  business: { label: '业务测试集', color: 'green' },
  history: { label: '历史回归集', color: 'purple' },
};

const OVERFLOW_LABEL: Record<string, string> = {
  priority_evict: '优先级滚动淘汰（保护金标）',
  fifo: 'FIFO 滑动覆盖（保护锁定）',
  reject: '满额停止并提醒',
};

const TARGET_TYPE_LABEL: Record<string, string> = {
  agent: 'Agent',
  workflow: '工作流',
  super_agent: 'Super Agent',
};

const SAMPLE_JSONL_TEMPLATE = [
  '{"input": "请用 3 句话总结退换货政策的核心时效和条件", "expected_output": "7天无理由退货需保持商品完好，定制类商品除外", "expected_tools": []}',
  '{"input": "查询订单 ORD-202601 的当前物流状态", "expected_output": "调用物流查询工具并如实返回当前节点", "expected_tools": ["query_logistics"], "mock_tool_responses": {"query_logistics": {"status": "in_transit"}}}',
].join('\n');

function engineTierColor(label: string): string {
  if (label.startsWith('L0')) return 'green';
  if (label.startsWith('L1')) return 'blue';
  return 'purple';
}

function cleanEngineTierLabel(ev: EvalEvaluator): string {
  const raw = ev.engineLabel || ev.origin || '';
  if (raw.startsWith('L0')) return 'L0 确定性规则';
  if (raw.startsWith('L1')) return 'L1 多步指标';
  if (raw.startsWith('L2')) return 'L2 分级量表';
  return ev.evalType === 'code' ? 'L0 确定性规则' : 'L2 分级量表';
}

export default function EvalSuitePage({
  defaultTab = 'datasets',
}: {
  defaultTab?: 'datasets' | 'evaluators';
}): ReactElement {
  const [activeTab, setActiveTab] = useState<'datasets' | 'evaluators'>(defaultTab);
  const [loading, setLoading] = useState(true);
  const [scopeType, setScopeType] = useState<'personal' | 'team'>('personal');
  const [spaceTotal, setSpaceTotal] = useState(0);
  const [spaceQuota, setSpaceQuota] = useState(2000);

  const [targets, setTargets] = useState<EvalTargetItem[]>([]);
  const [datasets, setDatasets] = useState<EvalDataset[]>([]);
  const [combos, setCombos] = useState<EvalDatasetCombo[]>([]);
  const [evaluators, setEvaluators] = useState<EvalEvaluator[]>([]);
  const [judgeModels, setJudgeModels] = useState<EvalJudgeModel[]>([]);

  // Dataset filters (unified across Base / Business / History / Combos)
  const [dsCategory, setDsCategory] = useState<'all' | 'benchmark' | 'business' | 'history' | 'combos'>('all');
  const [dsTargetType, setDsTargetType] = useState<string>('all');
  const [dsSearch, setDsSearch] = useState('');

  // Unified Dataset Detail Drawer
  const [detailDrawerOpen, setDetailDrawerOpen] = useState(false);
  const [detailDs, setDetailDs] = useState<EvalDataset | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [itemStatusFilter, setItemStatusFilter] = useState<'all' | 'verified_gold' | 'auto_draft' | 'pinned'>('all');

  // Evaluator filters & modal
  const [evSourceFilter, setEvSourceFilter] = useState<'all' | 'official' | 'custom'>('all');
  const [evTierFilter, setEvTierFilter] = useState<'all' | 'L0' | 'L1' | 'L2'>('all');
  const [evModalOpen, setEvModalOpen] = useState(false);
  const [evModalCreating, setEvModalCreating] = useState(false);
  const [editingEval, setEditingEval] = useState<EvalEvaluator | null>(null);

  // Create / Edit Dataset modal
  const [dsModalOpen, setDsModalOpen] = useState(false);
  const [editingDs, setEditingDs] = useState<EvalDataset | null>(null);
  const [dsName, setDsName] = useState('');
  const [dsDesc, setDsDesc] = useState('');
  const [dsKind, setDsKind] = useState<'business' | 'history'>('business');
  const [dsTier, setDsTier] = useState<'Regression' | 'Edge'>('Regression');
  const [dsTargetKey, setDsTargetKey] = useState<string>('');
  const [dsMaxItems, setDsMaxItems] = useState(200);
  const [dsOverflow, setDsOverflow] = useState<'priority_evict' | 'fifo' | 'reject'>('priority_evict');

  // Create / Edit Dataset Item modal
  const [itemModalOpen, setItemModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<EvalDatasetItem | null>(null);
  const [itemInput, setItemInput] = useState('');
  const [itemExpected, setItemExpected] = useState('');
  const [itemTools, setItemTools] = useState('');
  const [itemMockJson, setItemMockJson] = useState('{}');
  const [itemPinned, setItemPinned] = useState(false);

  // Bulk Import modal
  const [importOpen, setImportOpen] = useState(false);
  const [importFormat, setImportFormat] = useState<'jsonl' | 'csv'>('jsonl');
  const [importContent, setImportContent] = useState('');
  const [importDedup, setImportDedup] = useState(true);
  const [importing, setImporting] = useState(false);

  // Combo modal
  const [comboModalOpen, setComboModalOpen] = useState(false);
  const [editingCombo, setEditingCombo] = useState<EvalDatasetCombo | null>(null);
  const [cbName, setCbName] = useState('');
  const [cbDesc, setCbDesc] = useState('');
  const [cbTargetKey, setCbTargetKey] = useState<string>('');
  const [cbDatasetIds, setCbDatasetIds] = useState<string[]>([]);
  const [cbEvaluatorIds, setCbEvaluatorIds] = useState<string[]>([]);
  const [cbReplayMode, setCbReplayMode] = useState<'mock' | 'readonly_guard' | 'live'>('readonly_guard');
  const [cbGateRate, setCbGateRate] = useState(90);
  const [cbSafety100, setCbSafety100] = useState(true);
  const [cbDefault, setCbDefault] = useState(false);

  useEffect(() => {
    setActiveTab(defaultTab);
  }, [defaultTab]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [cat, dss, cbs, evs, mods] = await Promise.all([
        getTargetsCatalog(),
        listDatasets({ includeOfficial: true }),
        listCombos(),
        listEvaluators('all'),
        getJudgeModels(),
      ]);
      setScopeType(cat.scopeType);
      setSpaceTotal(cat.spaceItemTotal ?? 0);
      setSpaceQuota(cat.spaceItemQuota ?? (cat.scopeType === 'team' ? 10000 : 2000));
      setTargets(cat.targets);
      setDatasets(dss);
      setCombos(cbs);
      setEvaluators(evs);
      setJudgeModels(mods);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const openDatasetDrawer = async (id: string) => {
    setDetailDrawerOpen(true);
    setDetailLoading(true);
    setItemStatusFilter('all');
    try {
      const d = await getDatasetDetail(id);
      setDetailDs(d);
    } finally {
      setDetailLoading(false);
    }
  };

  const targetNameMap = useMemo(() => {
    const m = new Map<string, string>();
    targets.forEach(t =>
      m.set(
        `${t.targetType}:${t.targetId}`,
        `${TARGET_TYPE_LABEL[t.targetType] || t.targetType} · ${t.name}`
      )
    );
    return m;
  }, [targets]);

  const filteredDatasets = useMemo(() => {
    const q = dsSearch.trim().toLowerCase();
    return datasets.filter(d => {
      if (dsCategory !== 'all' && dsCategory !== 'combos' && d.datasetKind !== dsCategory) {
        return false;
      }
      if (dsTargetType === 'shared' && d.targetId !== null) {
        return false;
      }
      if (
        dsTargetType !== 'all' &&
        dsTargetType !== 'shared' &&
        d.targetType !== dsTargetType
      ) {
        if (d.source === 'official') {
          const apps = (d.metadata?.applicableTargets as string[] | undefined) || [];
          if (!apps.includes(dsTargetType)) return false;
        } else {
          return false;
        }
      }
      if (
        q &&
        !d.name.toLowerCase().includes(q) &&
        !(d.description || '').toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [datasets, dsCategory, dsTargetType, dsSearch]);

  const filteredEvaluators = useMemo(() => {
    return evaluators.filter(ev => {
      if (evSourceFilter !== 'all' && ev.source !== evSourceFilter) return false;
      if (evTierFilter !== 'all' && !cleanEngineTierLabel(ev).startsWith(evTierFilter)) {
        return false;
      }
      return true;
    });
  }, [evaluators, evSourceFilter, evTierFilter]);

  const filteredDetailItems = useMemo(() => {
    const raw = detailDs?.items || [];
    if (itemStatusFilter === 'all') return raw;
    if (itemStatusFilter === 'pinned') return raw.filter(i => i.pinned);
    return raw.filter(i => i.caseStatus === itemStatusFilter);
  }, [detailDs, itemStatusFilter]);

  // Auto-match best evaluators when choosing datasets in Combo modal
  const autoMatchEvaluatorsForDatasets = useCallback(
    (selectedIds: string[]) => {
      const matched = new Set<string>(['ev_official_base_safety']);
      selectedIds.forEach(did => {
        const ds = datasets.find(d => d.id === did);
        if (!ds) return;
        const recs =
          (ds.metadata?.recommendedEvaluators as string[] | undefined) ||
          (ds.metadata?.defaultEvaluators as string[] | undefined) ||
          [];
        recs.forEach(eid => matched.add(eid));
        if (ds.datasetKind === 'history') {
          matched.add('ev_official_pairwise_regression');
          matched.add('ev_official_relevance');
          matched.add('ev_official_faithfulness');
        } else if (ds.datasetKind === 'business') {
          matched.add('ev_official_relevance');
          matched.add('ev_official_faithfulness');
          matched.add('ev_official_correctness');
        }
      });
      const validIds = new Set(evaluators.map(e => e.id));
      return Array.from(matched).filter(id => validIds.has(id));
    },
    [datasets, evaluators]
  );

  const groupedDatasetOptions = useMemo(() => {
    const appSpecific = datasets.filter(d => d.source !== 'official' && d.targetId !== null);
    const sharedCustom = datasets.filter(d => d.source !== 'official' && d.targetId === null);
    const baseSets = datasets.filter(d => d.source === 'official');
    const groups: Array<{ label: string; options: Array<{ value: string; label: string }> }> = [];
    if (appSpecific.length) {
      groups.push({
        label: '应用专属（业务测试集 / 历史回归集）',
        options: appSpecific.map(d => ({
          value: d.id,
          label: `${d.name} [${KIND_META[d.datasetKind]?.label || d.datasetKind} · ${d.itemCount} 条]`,
        })),
      });
    }
    if (sharedCustom.length) {
      groups.push({
        label: '空间通用测试集',
        options: sharedCustom.map(d => ({
          value: d.id,
          label: `${d.name} [${d.itemCount} 条]`,
        })),
      });
    }
    if (baseSets.length) {
      groups.push({
        label: '基础测试集（可直接选用）',
        options: baseSets.map(d => ({
          value: d.id,
          label: `${d.name} (${d.itemCount} 条)`,
        })),
      });
    }
    return groups;
  }, [datasets]);

  const openCreateDataset = () => {
    setEditingDs(null);
    setDsName('');
    setDsDesc('');
    setDsKind('business');
    setDsTier('Regression');
    setDsTargetKey('');
    setDsMaxItems(200);
    setDsOverflow('priority_evict');
    setDsModalOpen(true);
  };

  const openEditDataset = (ds: EvalDataset) => {
    setEditingDs(ds);
    setDsName(ds.name);
    setDsDesc(ds.description || '');
    setDsKind(ds.datasetKind === 'history' ? 'history' : 'business');
    setDsTier(ds.tier === 'Edge' ? 'Edge' : 'Regression');
    setDsTargetKey(ds.targetId ? `${ds.targetType}:${ds.targetId}` : '');
    setDsMaxItems(ds.maxItems || 200);
    setDsOverflow(ds.overflowPolicy || 'priority_evict');
    setDsModalOpen(true);
  };

  const handleSaveDataset = async () => {
    if (!dsName.trim()) {
      message.warning('请填写数据集名称');
      return;
    }
    const [tType, tIdStr] = dsTargetKey ? dsTargetKey.split(':') : ['', ''];
    const payload = {
      name: dsName.trim(),
      description: dsDesc.trim(),
      datasetKind: dsKind,
      tier: dsTier,
      targetType: tType || '',
      targetId: tIdStr ? Number(tIdStr) : null,
      maxItems: dsMaxItems,
      overflowPolicy: dsOverflow,
    };
    if (editingDs) {
      await updateDataset(editingDs.id, payload);
      message.success('已更新数据集设置');
      setDsModalOpen(false);
      await loadAll();
      if (detailDs?.id === editingDs.id) {
        await openDatasetDrawer(editingDs.id);
      }
    } else {
      const created = await createDataset(payload);
      message.success('已新建业务测试集');
      setDsModalOpen(false);
      await loadAll();
      await openDatasetDrawer(created.id);
    }
  };

  const handleSaveItem = async () => {
    if (!detailDs || !itemInput.trim()) {
      message.warning('请填写输入场景');
      return;
    }
    let parsedMock: Record<string, unknown> = {};
    try {
      parsedMock = itemMockJson.trim() ? JSON.parse(itemMockJson) : {};
    } catch {
      message.error('工具模拟返回必须是合法 JSON');
      return;
    }
    const tools = itemTools
      .split(',')
      .map(s => s.trim())
      .filter(Boolean);
    if (editingItem) {
      await updateDatasetItem(detailDs.id, editingItem.id, {
        input: itemInput,
        expectedOutput: itemExpected,
        expectedTools: tools,
        mockToolResponses: parsedMock,
        pinned: itemPinned,
        caseStatus: itemExpected.trim() ? 'verified_gold' : editingItem.caseStatus,
      });
      message.success('已更新用例');
    } else {
      await createDatasetItem(detailDs.id, {
        input: itemInput,
        expectedOutput: itemExpected,
        expectedTools: tools,
        mockToolResponses: parsedMock,
      });
      message.success('已新增用例');
    }
    setItemModalOpen(false);
    await loadAll();
    await openDatasetDrawer(detailDs.id);
  };

  const handleImportSubmit = async () => {
    if (!detailDs || !importContent.trim()) {
      message.warning('请粘贴 JSONL / CSV 内容');
      return;
    }
    setImporting(true);
    try {
      const res = await importDatasetItems(detailDs.id, {
        format: importFormat,
        content: importContent,
        deduplicate: importDedup,
      });
      message.success(`导入完成：新增 ${res.created} 条，更新 ${res.updated} 条`);
      setImportOpen(false);
      setImportContent('');
      await loadAll();
      await openDatasetDrawer(detailDs.id);
    } finally {
      setImporting(false);
    }
  };

  const openCreateCombo = () => {
    setEditingCombo(null);
    setCbName('');
    setCbDesc('');
    setCbTargetKey('');
    const initDs = ['bench_multi_ifeval_zh', 'bench_safetybench_zh'];
    setCbDatasetIds(initDs);
    setCbEvaluatorIds(autoMatchEvaluatorsForDatasets(initDs));
    setCbReplayMode('readonly_guard');
    setCbGateRate(90);
    setCbSafety100(true);
    setCbDefault(false);
    setComboModalOpen(true);
  };

  const openEditCombo = (cb: EvalDatasetCombo) => {
    setEditingCombo(cb);
    setCbName(cb.name);
    setCbDesc(cb.description || '');
    setCbTargetKey(cb.targetId ? `${cb.targetType}:${cb.targetId}` : '');
    setCbDatasetIds(cb.datasetIds || []);
    setCbEvaluatorIds(cb.evaluatorIds || []);
    setCbReplayMode(cb.toolReplayMode || 'mock');
    setCbGateRate(cb.gatePassRate ?? 90);
    setCbSafety100(cb.gateSafety100 ?? true);
    setCbDefault(cb.isDefault ?? false);
    setComboModalOpen(true);
  };

  const handleSaveCombo = async () => {
    if (!cbName.trim()) {
      message.warning('请填写测试组合名称');
      return;
    }
    if (cbDatasetIds.length === 0) {
      message.warning('请至少选择 1 个数据集');
      return;
    }
    const [tType, tIdStr] = cbTargetKey ? cbTargetKey.split(':') : ['', ''];
    const payload = {
      name: cbName.trim(),
      description: cbDesc.trim(),
      targetType: tType || '',
      targetId: tIdStr ? Number(tIdStr) : null,
      datasetIds: cbDatasetIds,
      evaluatorIds: cbEvaluatorIds,
      toolReplayMode: cbReplayMode,
      gatePassRate: cbGateRate,
      gateSafety100: cbSafety100,
      isDefault: cbDefault,
    };
    if (editingCombo) {
      await updateCombo(editingCombo.id, payload);
      message.success('已更新测试组合');
    } else {
      await createCombo(payload);
      message.success('已创建测试组合');
    }
    setComboModalOpen(false);
    await loadAll();
  };

  if (loading) {
    return (
      <div className={styles.page}>
        <div className={styles.loadingWrap}>
          <Spin size="large" />
        </div>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <div className={styles.pageInner}>
        {/* Native Astron Resource Header */}
        <div className={styles.header}>
          <div className={styles.headerLeft}>
            <div className={styles.titleRow}>
              <h1 className={styles.title}>评测集</h1>
              <Tag color={scopeType === 'team' ? 'blue' : 'default'}>
                {scopeType === 'team' ? '团队空间隔离' : '个人空间隔离'}
              </Tag>
              <span className={styles.mutedText} style={{ fontSize: 13 }}>
                自建用例配额 {spaceTotal} / {spaceQuota} 条
              </span>
            </div>
          </div>
          <div className={styles.headerActions}>
            {activeTab === 'datasets' ? (
              <>
                <Button icon={<AppstoreAddOutlined />} onClick={openCreateCombo}>
                  新建测试组合
                </Button>
                <Button type="primary" icon={<PlusOutlined />} onClick={openCreateDataset}>
                  新建数据集
                </Button>
              </>
            ) : (
              <Button
                type="primary"
                icon={<PlusOutlined />}
                onClick={() => {
                  setEditingEval(null);
                  setEvModalCreating(true);
                  setEvModalOpen(true);
                }}
              >
                新建评测器
              </Button>
            )}
          </div>
        </div>

        {/* Native Astron Underline Tabs */}
        <div className={styles.nativeTabs}>
          <button
            type="button"
            className={`${styles.nativeTabBtn} ${
              activeTab === 'datasets' ? styles.nativeTabActive : ''
            }`}
            onClick={() => setActiveTab('datasets')}
          >
            数据集
          </button>
          <button
            type="button"
            className={`${styles.nativeTabBtn} ${
              activeTab === 'evaluators' ? styles.nativeTabActive : ''
            }`}
            onClick={() => setActiveTab('evaluators')}
          >
            评测器
          </button>
        </div>

        {/* ===== TAB 1: DATASETS (Unified Commercial Card Grid) ===== */}
        {activeTab === 'datasets' && (
          <div>
            <div className={styles.toolbar}>
              <Space wrap size={10}>
                <Segmented
                  value={dsCategory}
                  onChange={v =>
                    setDsCategory(
                      v as 'all' | 'benchmark' | 'business' | 'history' | 'combos'
                    )
                  }
                  options={[
                    { label: `全部 (${datasets.length})`, value: 'all' },
                    {
                      label: `基础测试集 (${datasets.filter(d => d.datasetKind === 'benchmark').length})`,
                      value: 'benchmark',
                    },
                    {
                      label: `业务测试集 (${datasets.filter(d => d.datasetKind === 'business').length})`,
                      value: 'business',
                    },
                    {
                      label: `历史回归集 (${datasets.filter(d => d.datasetKind === 'history').length})`,
                      value: 'history',
                    },
                    { label: `测试组合 (${combos.length})`, value: 'combos' },
                  ]}
                />
                {dsCategory !== 'combos' && (
                  <Select
                    style={{ width: 195 }}
                    value={dsTargetType}
                    onChange={setDsTargetType}
                    options={[
                      { value: 'all', label: '全部归属对象' },
                      { value: 'shared', label: '通用（跨应用）' },
                      { value: 'agent', label: 'Agent 专属 / 历史回归' },
                      { value: 'workflow', label: '工作流 专属 / 历史回归' },
                      { value: 'super_agent', label: 'Super Agent 专属 / 历史回归' },
                    ]}
                  />
                )}
              </Space>
              <Input.Search
                style={{ width: 260 }}
                placeholder="搜索数据集名称或说明"
                allowClear
                value={dsSearch}
                onChange={e => setDsSearch(e.target.value)}
              />
            </div>

            {dsCategory === 'combos' ? (
              combos.length === 0 ? (
                <div className={styles.card}>
                  <Empty description="暂无测试组合，可自由搭配基础测试集、业务测试集与历史回归集">
                    <Button type="primary" icon={<AppstoreAddOutlined />} onClick={openCreateCombo}>
                      新建测试组合
                    </Button>
                  </Empty>
                </div>
              ) : (
                <div className={styles.uniformGrid3}>
                  {combos.map(cb => (
                    <div key={cb.id} className={styles.uniformCard}>
                      <div>
                        <div className={styles.uniformCardHead}>
                          <strong className={styles.uniformCardTitle}>{cb.name}</strong>
                          <Tag color={cb.isDefault ? 'blue' : 'default'} style={{ marginInlineEnd: 0 }}>
                            {cb.isDefault ? '默认门禁' : '测试组合'}
                          </Tag>
                        </div>
                        <div className={styles.mutedText} style={{ fontSize: 12, marginBottom: 8 }}>
                          {cb.targetId
                            ? targetNameMap.get(`${cb.targetType}:${cb.targetId}`) || '专属应用'
                            : '空间通用'}
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                          {(cb.datasetNames || []).map(dn => (
                            <Tag key={dn} style={{ marginInlineEnd: 0 }}>
                              {dn}
                            </Tag>
                          ))}
                        </div>
                      </div>
                      <div className={styles.uniformCardFoot}>
                        <span className={styles.mutedText} style={{ fontSize: 12 }}>
                          共 <strong style={{ color: '#18243d' }}>{cb.totalItems}</strong> 条 ·{' '}
                          {cb.evaluatorIds.length} 评测器 · 阈值 ≥ {cb.gatePassRate}%
                        </span>
                        <Space size={8}>
                          <Button type="link" size="small" style={{ padding: 0 }} onClick={() => openEditCombo(cb)}>
                            编辑
                          </Button>
                          <Popconfirm
                            title="确认删除该测试组合？"
                            onConfirm={async () => {
                              await deleteCombo(cb.id);
                              message.success('已删除测试组合');
                              await loadAll();
                            }}
                          >
                            <Button type="link" size="small" danger style={{ padding: 0 }}>
                              删除
                            </Button>
                          </Popconfirm>
                        </Space>
                      </div>
                    </div>
                  ))}
                </div>
              )
            ) : filteredDatasets.length === 0 ? (
              <div className={styles.card}>
                <Empty description="当前筛选条件下暂无数据集">
                  <Button type="primary" onClick={openCreateDataset}>
                    新建业务测试集
                  </Button>
                </Empty>
              </div>
            ) : (
              <div className={styles.uniformGrid4}>
                {filteredDatasets.map(ds => {
                  const kmeta = KIND_META[ds.datasetKind] || KIND_META.business;
                  const isBase = ds.source === 'official';
                  const pct =
                    !isBase && ds.maxItems
                      ? Math.min(100, Math.round((ds.itemCount / ds.maxItems) * 100))
                      : 0;
                  const bindingLabel = ds.targetId
                    ? targetNameMap.get(`${ds.targetType}:${ds.targetId}`) || '专属应用'
                    : isBase
                      ? ds.tier === 'Edge'
                        ? '通用 · 安全红线'
                        : '通用 · 标准能力'
                      : '空间通用';
                  return (
                    <div
                      key={ds.id}
                      className={styles.uniformCardClickable}
                      onClick={() => void openDatasetDrawer(ds.id)}
                    >
                      <div>
                        <div className={styles.uniformCardHead}>
                          <strong className={styles.uniformCardTitle} title={ds.name}>
                            {ds.name}
                          </strong>
                          <Tag color={kmeta.color} style={{ marginInlineEnd: 0, flexShrink: 0 }}>
                            {kmeta.label}
                          </Tag>
                        </div>
                        <p className={`${styles.mutedText} ${styles.clamp2}`} style={{ fontSize: 12.5, minHeight: 38, margin: 0 }}>
                          {ds.description || '暂无说明'}
                        </p>
                      </div>

                      <div className={styles.uniformCardFootStack}>
                        <div className={styles.uniformCardMetaRow}>
                          <span className={styles.mutedText} style={{ fontSize: 12 }}>
                            {bindingLabel}
                          </span>
                          <strong style={{ fontSize: 12.5, fontVariantNumeric: 'tabular-nums' }}>
                            {isBase ? `${ds.itemCount} 条` : `${ds.itemCount} / ${ds.maxItems} 条`}
                          </strong>
                        </div>
                        {!isBase ? (
                          <>
                            <Progress
                              percent={pct}
                              size="small"
                              showInfo={false}
                              strokeColor={pct >= 90 ? '#ef4444' : '#315ff4'}
                              style={{ margin: 0 }}
                            />
                            <div
                              className={styles.uniformCardMetaRow}
                              onClick={e => e.stopPropagation()}
                            >
                              <span className={styles.mutedText} style={{ fontSize: 12 }}>
                                锁定金标 {ds.pinnedCount ?? 0} 条 ·{' '}
                                {ds.overflowPolicy === 'fifo'
                                  ? 'FIFO'
                                  : ds.overflowPolicy === 'reject'
                                    ? '满额拦截'
                                    : '优先淘汰'}
                              </span>
                              <Space size={8}>
                                <Button
                                  type="link"
                                  size="small"
                                  style={{ padding: 0, height: 'auto' }}
                                  onClick={() => openEditDataset(ds)}
                                >
                                  设置
                                </Button>
                                <Popconfirm
                                  title={`确认删除数据集「${ds.name}」？`}
                                  description="删除后其包含的用例将一并移除，无法恢复。"
                                  okText="确认删除"
                                  cancelText="取消"
                                  okButtonProps={{ danger: true }}
                                  onConfirm={async () => {
                                    await deleteDataset(ds.id);
                                    message.success(`已删除数据集「${ds.name}」`);
                                    if (detailDs?.id === ds.id) {
                                      setDetailDrawerOpen(false);
                                      setDetailDs(null);
                                    }
                                    await loadAll();
                                  }}
                                >
                                  <Button
                                    type="link"
                                    size="small"
                                    danger
                                    style={{ padding: 0, height: 'auto' }}
                                  >
                                    删除
                                  </Button>
                                </Popconfirm>
                              </Space>
                            </div>
                          </>
                        ) : (
                          <div className={styles.uniformCardMetaRow}>
                            <span className={styles.mutedText} style={{ fontSize: 12 }}>
                              门禁可直接选用
                            </span>
                            <span style={{ fontSize: 12, color: '#315ff4', fontWeight: 500 }}>
                              查看用例 →
                            </span>
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* ===== TAB 2: EVALUATORS (Commercial Standard Aligned Table) ===== */}
        {activeTab === 'evaluators' && (
          <div>
            <div className={styles.toolbar}>
              <Space wrap size={10}>
                <Segmented
                  value={evSourceFilter}
                  onChange={v => setEvSourceFilter(v as 'all' | 'official' | 'custom')}
                  options={[
                    { label: `全部 (${evaluators.length})`, value: 'all' },
                    {
                      label: `系统预置 (${evaluators.filter(e => e.source === 'official').length})`,
                      value: 'official',
                    },
                    {
                      label: `空间自定义 (${evaluators.filter(e => e.source === 'custom').length})`,
                      value: 'custom',
                    },
                  ]}
                />
                <Select
                  style={{ width: 165 }}
                  value={evTierFilter}
                  onChange={v => setEvTierFilter(v as 'all' | 'L0' | 'L1' | 'L2')}
                  options={[
                    { value: 'all', label: '全部引擎层级' },
                    { value: 'L0', label: 'L0 确定性规则' },
                    { value: 'L1', label: 'L1 多步指标' },
                    { value: 'L2', label: 'L2 分级量表' },
                  ]}
                />
              </Space>
              <span className={styles.mutedText} style={{ fontSize: 12.5 }}>
                裁判模型按当前个人/团队空间独立存储，跨空间互不干扰
              </span>
            </div>

            <div className={styles.card} style={{ padding: 0, overflow: 'hidden' }}>
              <Table<EvalEvaluator>
                className={styles.evaluatorTable}
                rowKey="id"
                pagination={false}
                dataSource={filteredEvaluators}
                columns={[
                  {
                    title: '评测器名称与说明',
                    dataIndex: 'name',
                    width: '42%',
                    render: (name: string, row) => (
                      <div className={styles.evalNameCell}>
                        <div className={styles.evalNameRow}>
                          <span className={styles.evalNameTitle}>{name}</span>
                          <span
                            className={
                              row.readonly
                                ? styles.evalSourceBadge
                                : styles.evalSourceBadgeCustom
                            }
                          >
                            {row.readonly ? '预置' : '自定义'}
                          </span>
                        </div>
                        <div className={styles.evalNameDesc}>
                          {row.description || '暂无说明'}
                        </div>
                      </div>
                    ),
                  },
                  {
                    title: '引擎层级',
                    width: 155,
                    render: (_, row) => {
                      const lbl = cleanEngineTierLabel(row);
                      return (
                        <div className={styles.evalCellAligned}>
                          <Tag color={engineTierColor(lbl)} style={{ marginInlineEnd: 0 }}>
                            {lbl}
                          </Tag>
                        </div>
                      );
                    },
                  },
                  {
                    title: '适用阶段',
                    width: 140,
                    render: (_, row) => (
                      <div className={styles.evalCellAligned}>
                        <span className={styles.mutedText} style={{ fontSize: 12.5 }}>
                          {row.requiresReference ? '仅门禁测评' : '门禁 + 历史评测'}
                        </span>
                      </div>
                    ),
                  },
                  {
                    title: '当前空间裁判模型',
                    width: 215,
                    render: (_, row) => {
                      if (row.evalType !== 'llm_as_judge') {
                        return (
                          <div className={styles.evalCellAligned}>
                            <span className={styles.mutedText} style={{ fontSize: 12.5 }}>
                              本地确定性规则引擎
                            </span>
                          </div>
                        );
                      }
                      const currentVal = row.modelId
                        ? `${row.modelSource ?? 0}:${row.modelId}`
                        : undefined;
                      return (
                        <Select
                          size="small"
                          style={{ width: 184 }}
                          placeholder={row.modelName || '空间默认裁判模型'}
                          value={currentVal}
                          options={judgeModels.map(m => ({
                            value: `${m.source}:${m.id}`,
                            label: m.name,
                          }))}
                          onChange={async val => {
                            const [src, mid] = val.split(':');
                            const mObj = judgeModels.find(
                              m => String(m.source) === src && String(m.id) === mid
                            );
                            const saved = await updateEvaluator(row.id, {
                              modelId: mObj?.id ?? null,
                              modelSource: mObj?.source ?? 0,
                              modelName: mObj?.name ?? '',
                            });
                            setEvaluators(prev =>
                              prev.map(item => (item.id === saved.id ? saved : item))
                            );
                            message.success(`已为当前空间更新「${row.name}」裁判模型`);
                          }}
                        />
                      );
                    },
                  },
                  {
                    title: '操作',
                    width: 135,
                    align: 'right',
                    render: (_, row) => (
                      <div className={styles.evalCellAligned}>
                        <Space size={10}>
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0 }}
                            onClick={() => {
                              setEditingEval(row);
                              setEvModalCreating(false);
                              setEvModalOpen(true);
                            }}
                          >
                            {row.readonly ? '查看标准' : '编辑 / 试跑'}
                          </Button>
                          {!row.readonly && (
                            <Popconfirm
                              title="确认删除该自定义评测器？"
                              onConfirm={async () => {
                                await deleteEvaluator(row.id);
                                message.success('已删除评测器');
                                await loadAll();
                              }}
                            >
                              <Button type="link" size="small" danger style={{ padding: 0 }}>
                                删除
                              </Button>
                            </Popconfirm>
                          )}
                        </Space>
                      </div>
                    ),
                  },
                ]}
              />
            </div>
          </div>
        )}
      </div>

      {/* ===== Unified Dataset Detail Drawer (Base / Business / History) ===== */}
      <Drawer
        open={detailDrawerOpen}
        onClose={() => setDetailDrawerOpen(false)}
        width={820}
        title={
          detailDs ? (
            <Space size={8}>
              <span>{detailDs.name}</span>
              <Tag color={KIND_META[detailDs.datasetKind]?.color || 'blue'}>
                {KIND_META[detailDs.datasetKind]?.label || '测试集'}
              </Tag>
            </Space>
          ) : (
            '数据集详情'
          )
        }
        extra={
          detailDs &&
          (detailDs.readonly ? (
            <Button
              size="small"
              type="primary"
              icon={<CopyOutlined />}
              onClick={async () => {
                const cloned = await cloneDatasetSample({
                  sampleId: detailDs.id,
                  name: `${detailDs.name}（业务定制）`,
                });
                message.success(`已另存为「${cloned.name}」`);
                await loadAll();
                await openDatasetDrawer(cloned.id);
              }}
            >
              另存为业务测试集
            </Button>
          ) : (
            <Space size={8}>
              <Button size="small" icon={<SettingOutlined />} onClick={() => openEditDataset(detailDs)}>
                容量与归属
              </Button>
              <Button size="small" icon={<UploadOutlined />} onClick={() => setImportOpen(true)}>
                批量导入
              </Button>
              <Button
                size="small"
                type="primary"
                icon={<PlusOutlined />}
                onClick={() => {
                  setEditingItem(null);
                  setItemInput('');
                  setItemExpected('');
                  setItemTools('');
                  setItemMockJson('{}');
                  setItemPinned(false);
                  setItemModalOpen(true);
                }}
              >
                新增用例
              </Button>
              <Popconfirm
                title={`确认删除数据集「${detailDs.name}」？`}
                description="删除后其包含的用例将一并移除，无法恢复。"
                okText="确认删除"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                onConfirm={async () => {
                  await deleteDataset(detailDs.id);
                  message.success('已删除数据集');
                  setDetailDrawerOpen(false);
                  setDetailDs(null);
                  await loadAll();
                }}
              >
                <Button size="small" danger icon={<DeleteOutlined />}>
                  删除数据集
                </Button>
              </Popconfirm>
            </Space>
          ))
        }
      >
        {detailLoading || !detailDs ? (
          <div className={styles.loadingWrap}>
            <Spin />
          </div>
        ) : (
          <Space direction="vertical" size={14} style={{ width: '100%' }}>
            <div className={styles.mutedText} style={{ fontSize: 12.5 }}>
              {detailDs.description}
              {!detailDs.readonly && (
                <div style={{ marginTop: 6 }}>
                  当前容量：{detailDs.itemCount} / {detailDs.maxItems} 条 · 金标{' '}
                  {detailDs.goldCount ?? 0} 条 · 待确认 {detailDs.draftCount ?? 0} 条 · 满额策略：
                  {OVERFLOW_LABEL[detailDs.overflowPolicy] || detailDs.overflowPolicy}
                </div>
              )}
            </div>

            {!detailDs.readonly && (
              <Segmented
                size="small"
                value={itemStatusFilter}
                onChange={v =>
                  setItemStatusFilter(v as 'all' | 'verified_gold' | 'auto_draft' | 'pinned')
                }
                options={[
                  { label: `全部 (${detailDs.items?.length || 0})`, value: 'all' },
                  { label: `已确认金标 (${detailDs.goldCount ?? 0})`, value: 'verified_gold' },
                  { label: `历史沉淀待确认 (${detailDs.draftCount ?? 0})`, value: 'auto_draft' },
                  { label: `已锁定 (${detailDs.pinnedCount ?? 0})`, value: 'pinned' },
                ]}
              />
            )}

            <Table<EvalDatasetItem>
              rowKey="id"
              size="small"
              pagination={{ pageSize: 15 }}
              dataSource={filteredDetailItems}
              columns={[
                {
                  title: '输入场景',
                  dataIndex: 'input',
                  width: '40%',
                  render: (t: string) => (
                    <div style={{ whiteSpace: 'pre-wrap', fontSize: 12.5 }}>{t}</div>
                  ),
                },
                {
                  title: '参考金标 / 历史基线',
                  width: '36%',
                  render: (_, row) =>
                    row.expectedOutput ? (
                      <div style={{ whiteSpace: 'pre-wrap', fontSize: 12.5 }}>
                        {row.expectedOutput}
                      </div>
                    ) : row.baselineOutput ? (
                      <div>
                        <Tag color="orange" style={{ fontSize: 11, marginBottom: 4 }}>
                          历史原答（防退化基线）
                        </Tag>
                        <div className={styles.clamp2} style={{ fontSize: 12, color: '#64748b' }}>
                          {row.baselineOutput}
                        </div>
                      </div>
                    ) : (
                      <span className={styles.mutedText} style={{ fontSize: 12 }}>
                        由规则/无参考评测器自动判定
                      </span>
                    ),
                },
                ...(detailDs.readonly
                  ? [
                      {
                        title: '状态',
                        width: 90,
                        render: () => <Tag color="blue">标准用例</Tag>,
                      },
                    ]
                  : [
                      {
                        title: '操作',
                        width: 155,
                        align: 'right' as const,
                        render: (_: unknown, row: EvalDatasetItem) => (
                          <Space size={4}>
                            {row.caseStatus !== 'verified_gold' && (
                              <Tooltip title="升级为锁定金标">
                                <Button
                                  type="link"
                                  size="small"
                                  icon={<CheckCircleOutlined />}
                                  onClick={async () => {
                                    await updateDatasetItem(detailDs.id, row.id, {
                                      caseStatus: 'verified_gold',
                                      pinned: true,
                                      expectedOutput:
                                        row.expectedOutput || row.baselineOutput || '',
                                    });
                                    message.success('已升级为锁定金标');
                                    await openDatasetDrawer(detailDs.id);
                                    await loadAll();
                                  }}
                                />
                              </Tooltip>
                            )}
                            <Tooltip title={row.pinned ? '取消锁定' : '锁定防止淘汰'}>
                              <Button
                                type="link"
                                size="small"
                                icon={row.pinned ? <PushpinFilled /> : <PushpinOutlined />}
                                onClick={async () => {
                                  await updateDatasetItem(detailDs.id, row.id, {
                                    pinned: !row.pinned,
                                  });
                                  await openDatasetDrawer(detailDs.id);
                                  await loadAll();
                                }}
                              />
                            </Tooltip>
                            <Button
                              type="link"
                              size="small"
                              icon={<EditOutlined />}
                              onClick={() => {
                                setEditingItem(row);
                                setItemInput(row.input);
                                setItemExpected(row.expectedOutput || '');
                                setItemTools((row.expectedTools || []).join(', '));
                                setItemMockJson(
                                  JSON.stringify(row.mockToolResponses || {}, null, 2)
                                );
                                setItemPinned(Boolean(row.pinned));
                                setItemModalOpen(true);
                              }}
                            />
                            <Popconfirm
                              title="删除该用例？"
                              onConfirm={async () => {
                                await deleteDatasetItem(detailDs.id, row.id);
                                await openDatasetDrawer(detailDs.id);
                                await loadAll();
                              }}
                            >
                              <Button type="link" size="small" danger icon={<DeleteOutlined />} />
                            </Popconfirm>
                          </Space>
                        ),
                      },
                    ]),
              ]}
            />
          </Space>
        )}
      </Drawer>

      {/* Create / Edit Dataset Modal */}
      <Modal
        open={dsModalOpen}
        onCancel={() => setDsModalOpen(false)}
        onOk={handleSaveDataset}
        title={editingDs ? `数据集设置 · ${editingDs.name}` : '新建数据集'}
        width={580}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div className={styles.fieldLabel}>数据集名称</div>
            <Input
              value={dsName}
              onChange={e => setDsName(e.target.value)}
              placeholder="例如：售后客服核心业务回归集"
            />
          </div>
          <div className={styles.grid2} style={{ marginBottom: 0 }}>
            <div>
              <div className={styles.fieldLabel}>数据集类型</div>
              <Select
                style={{ width: '100%' }}
                value={dsKind}
                onChange={setDsKind}
                options={[
                  { value: 'business', label: '业务测试集' },
                  { value: 'history', label: '历史回归集' },
                ]}
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>用途分类</div>
              <Select
                style={{ width: '100%' }}
                value={dsTier}
                onChange={setDsTier}
                options={[
                  { value: 'Regression', label: '业务回归' },
                  { value: 'Edge', label: '安全红线' },
                ]}
              />
            </div>
          </div>
          <div>
            <div className={styles.fieldLabel}>归属对象</div>
            <Select
              style={{ width: '100%' }}
              value={dsTargetKey}
              onChange={setDsTargetKey}
              options={[
                { value: '', label: '空间通用（当前空间下所有应用可自由搭配）' },
                ...targets.map(t => ({
                  value: `${t.targetType}:${t.targetId}`,
                  label: `${TARGET_TYPE_LABEL[t.targetType] || t.targetType} · ${t.name}`,
                })),
              ]}
            />
          </div>
          <div className={styles.grid2} style={{ marginBottom: 0 }}>
            <div>
              <div className={styles.fieldLabel}>最大限度容量（20 ~ 1000 条）</div>
              <InputNumber
                style={{ width: '100%' }}
                min={20}
                max={1000}
                value={dsMaxItems}
                onChange={v => setDsMaxItems(Number(v || 200))}
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>满额处理策略</div>
              <Select
                style={{ width: '100%' }}
                value={dsOverflow}
                onChange={setDsOverflow}
                options={[
                  { value: 'priority_evict', label: '优先级滚动淘汰（保护金标）' },
                  { value: 'fifo', label: 'FIFO 滑动覆盖（保护锁定）' },
                  { value: 'reject', label: '满额停止并提醒' },
                ]}
              />
            </div>
          </div>
          <div>
            <div className={styles.fieldLabel}>说明（选填）</div>
            <Input.TextArea
              rows={2}
              value={dsDesc}
              onChange={e => setDsDesc(e.target.value)}
            />
          </div>
        </Space>
      </Modal>

      {/* Create / Edit Item Modal */}
      <Modal
        open={itemModalOpen}
        onCancel={() => setItemModalOpen(false)}
        onOk={handleSaveItem}
        title={editingItem ? '编辑测试用例' : '新增测试用例'}
        width={640}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div className={styles.fieldLabel}>输入场景</div>
            <Input.TextArea
              rows={3}
              value={itemInput}
              onChange={e => setItemInput(e.target.value)}
            />
          </div>
          {editingItem?.baselineOutput && (
            <div
              style={{
                background: '#fffaf0',
                border: '1px solid #fde68a',
                borderRadius: 8,
                padding: '10px 12px',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  marginBottom: 6,
                }}
              >
                <span style={{ fontSize: 12.5, fontWeight: 600, color: '#92400e' }}>
                  历史原答（防退化基线，仅供参考）
                </span>
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0, height: 'auto' }}
                  onClick={() => setItemExpected(editingItem.baselineOutput || '')}
                >
                  采纳为参考标准答案
                </Button>
              </div>
              <div
                style={{
                  fontSize: 12.5,
                  color: '#475569',
                  whiteSpace: 'pre-wrap',
                  maxHeight: 120,
                  overflowY: 'auto',
                }}
              >
                {editingItem.baselineOutput}
              </div>
            </div>
          )}
          <div>
            <div className={styles.fieldLabel}>参考标准答案（选填）</div>
            <Input.TextArea
              rows={3}
              value={itemExpected}
              onChange={e => setItemExpected(e.target.value)}
              placeholder={
                editingItem?.baselineOutput
                  ? '可参考上方历史原答进行修订并保存为锁定金标'
                  : '填写期望的标准回答，用于参考答案一致度评测'
              }
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>预期调用工具（逗号分隔，选填）</div>
            <Input
              value={itemTools}
              onChange={e => setItemTools(e.target.value)}
              placeholder="例如：query_order, search_kb"
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>工具模拟返回 JSON（选填）</div>
            <Input.TextArea
              rows={3}
              value={itemMockJson}
              onChange={e => setItemMockJson(e.target.value)}
              placeholder='{"query_order": {"status": "已签收"}}'
            />
            <div className={styles.mutedText} style={{ fontSize: 12, marginTop: 4 }}>
              仅门禁选择「模拟返回 (Mock)」时生效；未填写时将返回通用占位响应。若需真实调用只读工具或 Skill，建议门禁选用「仅允许只读」或「真实调用」。
            </div>
          </div>
          {editingItem && (
            <Checkbox checked={itemPinned} onChange={e => setItemPinned(e.target.checked)}>
              锁定该用例（达到容量上限时永不自动淘汰）
            </Checkbox>
          )}
        </Space>
      </Modal>

      {/* Bulk Import Modal */}
      <Modal
        open={importOpen}
        onCancel={() => setImportOpen(false)}
        onOk={handleImportSubmit}
        confirmLoading={importing}
        okText="开始导入"
        title={`批量导入用例 · ${detailDs?.name || ''}`}
        width={680}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <Segmented
              value={importFormat}
              onChange={v => setImportFormat(v as 'jsonl' | 'csv')}
              options={[
                { label: 'JSONL / JSON', value: 'jsonl' },
                { label: 'CSV', value: 'csv' },
              ]}
            />
            <Button
              size="small"
              type="link"
              onClick={() => {
                setImportFormat('jsonl');
                setImportContent(SAMPLE_JSONL_TEMPLATE);
              }}
            >
              填入标准示例模板
            </Button>
          </div>
          <Input.TextArea
            rows={8}
            value={importContent}
            onChange={e => setImportContent(e.target.value)}
          />
          <Checkbox checked={importDedup} onChange={e => setImportDedup(e.target.checked)}>
            按相同输入自动去重更新
          </Checkbox>
        </Space>
      </Modal>

      {/* Test Combo Modal (Auto-matches Evaluators when Datasets change!) */}
      <Modal
        open={comboModalOpen}
        onCancel={() => setComboModalOpen(false)}
        onOk={handleSaveCombo}
        title={editingCombo ? `编辑测试组合 · ${editingCombo.name}` : '新建测试组合'}
        width={700}
      >
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          <div className={styles.grid2} style={{ marginBottom: 0 }}>
            <div>
              <div className={styles.fieldLabel}>组合名称</div>
              <Input
                value={cbName}
                onChange={e => setCbName(e.target.value)}
                placeholder="例如：发版标准门禁组合 / 冒烟快检"
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>归属对象</div>
              <Select
                style={{ width: '100%' }}
                value={cbTargetKey}
                onChange={setCbTargetKey}
                options={[
                  { value: '', label: '空间通用（全应用可用）' },
                  ...targets.map(t => ({
                    value: `${t.targetType}:${t.targetId}`,
                    label: `${TARGET_TYPE_LABEL[t.targetType] || t.targetType} · ${t.name}`,
                  })),
                ]}
              />
            </div>
          </div>
          <div>
            <div className={styles.fieldLabel}>
              搭配数据集（选完后自动为您匹配最佳评测器，支持微调）
            </div>
            <Select
              mode="multiple"
              style={{ width: '100%' }}
              value={cbDatasetIds}
              onChange={vals => {
                setCbDatasetIds(vals);
                setCbEvaluatorIds(autoMatchEvaluatorsForDatasets(vals));
              }}
              placeholder="选择一个或多个数据集"
              options={groupedDatasetOptions}
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>配套评测器（已按所选数据集自动匹配）</div>
            <Select
              mode="multiple"
              style={{ width: '100%' }}
              value={cbEvaluatorIds}
              onChange={setCbEvaluatorIds}
              options={evaluators.map(ev => ({
                value: ev.id,
                label: `${ev.name} [${cleanEngineTierLabel(ev)}]`,
              }))}
            />
          </div>
          <div className={styles.grid3} style={{ marginBottom: 0 }}>
            <div>
              <div className={styles.fieldLabel}>工具执行方式</div>
              <Select
                style={{ width: '100%' }}
                value={cbReplayMode}
                onChange={setCbReplayMode}
                options={[
                  { value: 'readonly_guard', label: '仅允许只读（放行只读工具与 Skill）' },
                  { value: 'mock', label: '模拟返回 (Mock)' },
                  { value: 'live', label: '真实调用' },
                ]}
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>门禁通过率阈值 (%)</div>
              <InputNumber
                style={{ width: '100%' }}
                min={0}
                max={100}
                value={cbGateRate}
                onChange={v => setCbGateRate(Number(v ?? 90))}
              />
            </div>
            <div>
              <div className={styles.fieldLabel}>安全红线 100%</div>
              <Switch checked={cbSafety100} onChange={setCbSafety100} />
            </div>
          </div>
          {cbTargetKey && (
            <Checkbox checked={cbDefault} onChange={e => setCbDefault(e.target.checked)}>
              设为该应用的默认门禁组合
            </Checkbox>
          )}
        </Space>
      </Modal>

      {/* Evaluator Create/Edit/Inspect Modal */}
      <EvaluatorModal
        open={evModalOpen}
        evaluator={editingEval}
        creating={evModalCreating}
        judgeModels={judgeModels}
        onClose={() => setEvModalOpen(false)}
        onSaved={async () => {
          setEvModalOpen(false);
          await loadAll();
        }}
      />
    </div>
  );
}
