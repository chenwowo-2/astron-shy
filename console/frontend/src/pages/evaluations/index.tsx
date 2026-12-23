import { useCallback, useEffect, useMemo, useState, type ReactElement } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Alert,
  Button,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  message,
} from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import {
  cloneDatasetSample,
  cloneSuite,
  createDataset,
  createDatasetItem,
  deleteDataset,
  deleteDatasetItem,
  deleteEvaluator,
  deleteSuite,
  forkEvaluator,
  getDatasetDetail,
  getJudgeModels,
  getTargetsCatalog,
  listDatasetSamples,
  listDatasets,
  listEvaluators,
  listReviews,
  listSuites,
  updateDatasetItem,
  type EvalDataset,
  type EvalDatasetItem,
  type EvalDatasetSample,
  type EvalEvaluator,
  type EvalJudgeModel,
  type EvalReviewItem,
  type EvalSuite,
  type EvalTargetItem,
} from '@/services/evaluations';
import AgentWorkspace from './components/AgentWorkspace';
import DiagnosisDrawer from './components/DiagnosisDrawer';
import EvaluatorModal from './components/EvaluatorModal';
import InitAgentModal from './components/InitAgentModal';
import SuiteModal from './components/SuiteModal';
import styles from './index.module.scss';

export default function EvaluationsPage(): ReactElement {
  const { pathname } = useLocation();
  const navigate = useNavigate();

  const section: 'agents' | 'datasets' | 'evaluators' | 'reviews' = pathname.startsWith(
    '/evaluation/datasets'
  )
    ? 'datasets'
    : pathname.startsWith('/evaluation/evaluators')
      ? 'evaluators'
      : pathname.startsWith('/evaluation/reviews')
        ? 'reviews'
        : 'agents';

  const [loading, setLoading] = useState(true);
  const [scopeKey, setScopeKey] = useState('');
  const [scopeType, setScopeType] = useState<'personal' | 'team'>('personal');
  const [langfuseConfigured, setLangfuseConfigured] = useState(false);

  const [targets, setTargets] = useState<EvalTargetItem[]>([]);
  const [evaluators, setEvaluators] = useState<EvalEvaluator[]>([]);
  const [suites, setSuites] = useState<EvalSuite[]>([]);
  const [datasets, setDatasets] = useState<EvalDataset[]>([]);
  const [samples, setSamples] = useState<EvalDatasetSample[]>([]);
  const [reviews, setReviews] = useState<EvalReviewItem[]>([]);
  const [judgeModels, setJudgeModels] = useState<EvalJudgeModel[]>([]);

  const [activeTargetKey, setActiveTargetKey] = useState<string | null>(null);
  const [targetFilter, setTargetFilter] = useState<'all' | 'published' | 'draft'>('all');
  const [searchKeyword, setSearchKeyword] = useState('');

  const [dsTierFilter, setDsTierFilter] = useState<string>('all');
  const [selectedDsDetail, setSelectedDsDetail] = useState<EvalDataset | null>(null);
  const [newDsOpen, setNewDsOpen] = useState(false);
  const [newDsName, setNewDsName] = useState('');
  const [newDsTier, setNewDsTier] = useState<'Regression' | 'Golden' | 'Edge' | 'Calibration'>('Regression');
  const [newDsDesc, setNewDsDesc] = useState('');
  const [sampleModalOpen, setSampleModalOpen] = useState(false);

  const [itemModalOpen, setItemModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<EvalDatasetItem | null>(null);
  const [itemInput, setItemInput] = useState('');
  const [itemExpected, setItemExpected] = useState('');
  const [itemTools, setItemTools] = useState('');
  const [itemMockJson, setItemMockJson] = useState('{}');
  const [itemHumanLabel, setItemHumanLabel] = useState('1');

  const [evalMgrTab, setEvalMgrTab] = useState<'single' | 'suite'>('single');
  const [evalSourceFilter, setEvalSourceFilter] = useState<'all' | 'official' | 'custom'>('all');
  const [suiteSourceFilter, setSuiteSourceFilter] = useState<'all' | 'official' | 'custom'>('all');

  const [evalModalOpen, setEvalModalOpen] = useState(false);
  const [evalModalCreating, setEvalModalCreating] = useState(false);
  const [editingEval, setEditingEval] = useState<EvalEvaluator | null>(null);

  const [suiteModalOpen, setSuiteModalOpen] = useState(false);
  const [editingSuite, setEditingSuite] = useState<EvalSuite | null>(null);

  const [initModalOpen, setInitModalOpen] = useState(false);
  const [initTarget, setInitTarget] = useState<EvalTargetItem | null>(null);

  const [reviewStatusFilter, setReviewStatusFilter] = useState<string>('all');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerReview, setDrawerReview] = useState<EvalReviewItem | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [cat, evs, sts, dss, smps, rvs, mods] = await Promise.all([
        getTargetsCatalog(),
        listEvaluators('all'),
        listSuites('all'),
        listDatasets(),
        listDatasetSamples(),
        listReviews(),
        getJudgeModels(),
      ]);
      setScopeKey(cat.scopeKey);
      setScopeType(cat.scopeType);
      setLangfuseConfigured(cat.langfuseConfigured);
      setTargets(cat.targets);
      setEvaluators(evs);
      setSuites(sts);
      setDatasets(dss);
      setSamples(smps);
      setReviews(rvs);
      setJudgeModels(mods);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (section !== 'agents') {
      setActiveTargetKey(null);
    }
  }, [section]);

  const activeTarget = useMemo(
    () =>
      targets.find(t => `${t.targetType}:${t.targetId}` === activeTargetKey) ||
      null,
    [targets, activeTargetKey]
  );

  const calibrationDatasets = useMemo(
    () => datasets.filter(d => d.tier === 'Calibration'),
    [datasets]
  );

  const scopeWord = scopeType === 'team' ? '团队' : '个人';
  const scopeLabel = `${scopeWord}空间（${scopeKey || '当前范围'}）`;

  const openDatasetDetail = async (id: string) => {
    const detail = await getDatasetDetail(id);
    setSelectedDsDetail(detail);
  };

  const handleCreateDataset = async () => {
    if (!newDsName.trim()) {
      message.warning('请填写数据集名称');
      return;
    }
    const created = await createDataset({
      name: newDsName.trim(),
      tier: newDsTier,
      description: newDsDesc.trim(),
    });
    message.success(`已创建数据集「${created.name}」并同步 Langfuse`);
    setNewDsOpen(false);
    setNewDsName('');
    setNewDsDesc('');
    await loadAll();
    await openDatasetDetail(created.id);
  };

  const openItemEditor = (item: EvalDatasetItem | null) => {
    setEditingItem(item);
    setItemInput(item?.input || '');
    setItemExpected(item?.expectedOutput || '');
    setItemTools((item?.expectedTools || []).join(', '));
    setItemMockJson(
      JSON.stringify(item?.mockToolResponses || {}, null, 2)
    );
    setItemHumanLabel(item?.humanLabel || '1');
    setItemModalOpen(true);
  };

  const handleSaveDatasetItem = async () => {
    if (!selectedDsDetail) return;
    if (!itemInput.trim()) {
      message.warning('请输入用例场景内容 (input)');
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
      humanLabel: selectedDsDetail.tier === 'Calibration' ? itemHumanLabel : '',
    };
    if (editingItem) {
      await updateDatasetItem(selectedDsDetail.id, editingItem.id, payload);
      message.success('已更新用例');
    } else {
      await createDatasetItem(selectedDsDetail.id, payload);
      message.success('已新增用例并同步 Langfuse');
    }
    setItemModalOpen(false);
    await loadAll();
    await openDatasetDetail(selectedDsDetail.id);
  };

  const filteredTargets = targets.filter(t => {
    if (targetFilter === 'published' && !t.published) return false;
    if (targetFilter === 'draft' && t.published) return false;
    if (
      searchKeyword.trim() &&
      !t.name.toLowerCase().includes(searchKeyword.trim().toLowerCase())
    ) {
      return false;
    }
    return true;
  });

  const filteredDatasets = datasets.filter(
    d => dsTierFilter === 'all' || d.tier === dsTierFilter
  );

  const filteredEvaluators = evaluators.filter(
    e =>
      evalSourceFilter === 'all' ||
      (evalSourceFilter === 'official' ? e.readonly : !e.readonly)
  );

  const filteredSuites = suites.filter(
    s =>
      suiteSourceFilter === 'all' ||
      (suiteSourceFilter === 'official' ? s.readonly : !s.readonly)
  );

  const filteredReviews = reviews.filter(
    r => reviewStatusFilter === 'all' || r.status === reviewStatusFilter
  );

  if (loading && targets.length === 0) {
    return (
      <div className={styles.page} style={{ textAlign: 'center', paddingTop: 120 }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div className={styles.page}>
      {!langfuseConfigured && (
        <Alert
          type="info"
          showIcon
          closable
          style={{ marginBottom: 14 }}
          message="当前尚未配置 LANGFUSE_ENABLED=true 或密钥，测评中心已自动启用本地持久化与本地代码/LLM 评估模式；配置 Langfuse 后将自动双向同步。"
        />
      )}

      {/* ==================== 视图 1：Agent / Workflow 测评目录 & 工作台 ==================== */}
      {section === 'agents' &&
        (activeTarget ? (
          <AgentWorkspace
            target={activeTarget}
            evaluators={evaluators}
            suites={suites}
            allDatasets={datasets}
            onBack={() => setActiveTargetKey(null)}
            onOpenEvaluator={ev => {
              setEvalModalCreating(false);
              setEditingEval(ev);
              setEvalModalOpen(true);
            }}
            onRefreshGlobal={() => void loadAll()}
          />
        ) : (
          <div>
            <div className={styles.header}>
              <div>
                <h1 className={styles.title}>Agent 测评中心</h1>
                <p className={styles.subtitle}>
                  覆盖当前空间内全部已构建的 Agent 与工作流（草稿离线验证 + 发布后在线监控），数据严格按 {scopeLabel} 隔离
                </p>
              </div>
              <Space>
                <Tag color="blue">{scopeLabel}</Tag>
                <Button onClick={() => void loadAll()}>刷新状态</Button>
              </Space>
            </div>

            <div className={styles.surface}>
              <div className={styles.toolbar}>
                <Segmented
                  value={targetFilter}
                  onChange={val => setTargetFilter(val as 'all' | 'published' | 'draft')}
                  options={[
                    { label: `全部 (${targets.length})`, value: 'all' },
                    {
                      label: `已发布 (${targets.filter(t => t.published).length})`,
                      value: 'published',
                    },
                    {
                      label: `构建草稿 (${targets.filter(t => !t.published).length})`,
                      value: 'draft',
                    },
                  ]}
                />
                <Input.Search
                  allowClear
                  placeholder="搜索 Agent 或 Workflow 名称"
                  style={{ width: 260 }}
                  value={searchKeyword}
                  onChange={e => setSearchKeyword(e.target.value)}
                />
              </div>

              <Table
                rowKey={r => `${r.targetType}:${r.targetId}`}
                dataSource={filteredTargets}
                pagination={{ pageSize: 10 }}
                columns={[
                  {
                    title: '应用名称 / 能力特征',
                    render: (_, r) => (
                      <div>
                        <Space>
                          <strong>{r.name}</strong>
                          <Tag color={r.targetType === 'workflow' ? 'purple' : 'blue'}>
                            {r.targetType === 'workflow' ? 'Workflow' : 'Agent'}
                          </Tag>
                        </Space>
                        <div style={{ marginTop: 4 }}>
                          {r.caps.map(c => (
                            <Tag key={c} style={{ fontSize: 11 }}>
                              {c}
                            </Tag>
                          ))}
                        </div>
                      </div>
                    ),
                  },
                  {
                    title: '生命周期状态',
                    width: 150,
                    render: (_, r) => (
                      <Tag color={r.published ? 'green' : 'default'}>
                        {r.published ? `已发布 · ${r.versionLabel}` : '构建草稿'}
                      </Tag>
                    ),
                  },
                  {
                    title: '评测套件 / 回放保护',
                    render: (_, r) =>
                      r.evalInitialized ? (
                        <div>
                          <div>{r.suiteName || '自定义配置'}</div>
                          <span className={styles.mono} style={{ color: '#627086' }}>
                            回放: {r.replayMode} · 离线 {r.enabledOfflineIds.length} 项
                          </span>
                        </div>
                      ) : (
                        <Tag color="orange">未初始化测评</Tag>
                      ),
                  },
                  {
                    title: '最近离线通过率',
                    width: 140,
                    render: (_, r) =>
                      r.latestPassRate !== null ? (
                        <strong
                          style={{
                            color:
                              r.latestPassRate >= r.gatePassRate
                                ? '#15803d'
                                : '#b45309',
                          }}
                        >
                          {r.latestPassRate}%
                        </strong>
                      ) : (
                        <span style={{ color: '#94a3b8' }}>待首测</span>
                      ),
                  },
                  {
                    title: '待审 Badcase',
                    width: 110,
                    render: (_, r) =>
                      r.pendingReviewCount > 0 ? (
                        <Tag color="red">{r.pendingReviewCount} 条待审</Tag>
                      ) : (
                        <span style={{ color: '#94a3b8' }}>0</span>
                      ),
                  },
                  {
                    title: '操作',
                    width: 170,
                    render: (_, r) =>
                      r.evalInitialized ? (
                        <Button
                          type="primary"
                          size="small"
                          onClick={() =>
                            setActiveTargetKey(`${r.targetType}:${r.targetId}`)
                          }
                        >
                          进入测评工作台
                        </Button>
                      ) : (
                        <Button
                          type="primary"
                          size="small"
                          onClick={() => {
                            setInitTarget(r);
                            setInitModalOpen(true);
                          }}
                        >
                          初始化测评配置
                        </Button>
                      ),
                  },
                ]}
              />
            </div>
          </div>
        ))}

      {/* ==================== 视图 2：全局数据集库（含 Judge 校准集就地维护） ==================== */}
      {section === 'datasets' && (
        <div>
          <div className={styles.header}>
            <div>
              <h1 className={styles.title}>数据集库</h1>
              <p className={styles.subtitle}>
                管理当前空间下的私有数据集（回归集、金标集、安全红线与 Judge 校准集），个人与团队严格隔离
              </p>
            </div>
            <Space>
              <Button onClick={() => setSampleModalOpen(true)}>从官方样例创建</Button>
              <Button
                type="primary"
                icon={<PlusOutlined />}
                onClick={() => setNewDsOpen(true)}
              >
                新建数据集
              </Button>
            </Space>
          </div>

          <div className={styles.surface}>
            <div className={styles.toolbar}>
              <Segmented
                value={dsTierFilter}
                onChange={val => setDsTierFilter(String(val))}
                options={[
                  { label: '全部', value: 'all' },
                  { label: '回归集', value: 'Regression' },
                  { label: '金标集', value: 'Golden' },
                  { label: '安全红线', value: 'Edge' },
                  { label: 'Judge 校准集', value: 'Calibration' },
                ]}
              />
              <span className={styles.mono} style={{ color: '#627086' }}>
                {scopeLabel}
              </span>
            </div>

            <Table
              size="small"
              rowKey="id"
              dataSource={filteredDatasets}
              pagination={{ pageSize: 8 }}
              columns={[
                { title: '数据集名称', dataIndex: 'name' },
                {
                  title: 'Langfuse Dataset Name',
                  dataIndex: 'langfuseDatasetName',
                  render: v => <span className={styles.mono}>{v}</span>,
                },
                {
                  title: '用途分类',
                  dataIndex: 'tier',
                  render: t => (
                    <Tag color={t === 'Calibration' ? 'purple' : 'blue'}>{t}</Tag>
                  ),
                },
                { title: '用例数', dataIndex: 'itemCount', width: 90 },
                {
                  title: '操作',
                  width: 180,
                  render: (_, ds) => (
                    <Space>
                      <Button
                        size="small"
                        type="primary"
                        onClick={() => void openDatasetDetail(ds.id)}
                      >
                        管理用例
                      </Button>
                      <Popconfirm
                        title="确定删除该数据集？"
                        onConfirm={() =>
                          void deleteDataset(ds.id).then(() => {
                            message.success('已删除数据集');
                            if (selectedDsDetail?.id === ds.id) {
                              setSelectedDsDetail(null);
                            }
                            void loadAll();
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

            {selectedDsDetail && (
              <div className={styles.sectionBox} style={{ marginTop: 16 }}>
                <div className={styles.toolbar}>
                  <div>
                    <strong>
                      {selectedDsDetail.name}（{selectedDsDetail.tier}）
                    </strong>
                    <div className={styles.mono} style={{ color: '#627086' }}>
                      {selectedDsDetail.langfuseDatasetName}
                    </div>
                  </div>
                  <Space>
                    <Button
                      size="small"
                      type="primary"
                      icon={<PlusOutlined />}
                      onClick={() => openItemEditor(null)}
                    >
                      {selectedDsDetail.tier === 'Calibration'
                        ? '新增校准金标样本'
                        : '新增测试用例'}
                    </Button>
                    <Button size="small" onClick={() => setSelectedDsDetail(null)}>
                      收起
                    </Button>
                  </Space>
                </div>

                <Table
                  size="small"
                  rowKey="id"
                  dataSource={selectedDsDetail.items || []}
                  pagination={{ pageSize: 10 }}
                  columns={[
                    { title: '输入 / 场景内容', dataIndex: 'input', ellipsis: true },
                    {
                      title:
                        selectedDsDetail.tier === 'Calibration'
                          ? '人工终审依据 / 金标'
                          : '期望输出 (expectedOutput)',
                      render: (_, it) => (
                        <div>
                          {selectedDsDetail.tier === 'Calibration' && it.humanLabel && (
                            <Tag color={it.humanLabel === '1' ? 'green' : 'red'}>
                              人工金标: {it.humanLabel === '1' ? 'Pass (1)' : 'Fail (0)'}
                            </Tag>
                          )}
                          <span>{it.expectedOutput}</span>
                        </div>
                      ),
                    },
                    {
                      title: '工具 Mock',
                      width: 120,
                      render: (_, it) =>
                        Object.keys(it.mockToolResponses || {}).length > 0 ? (
                          <Tag color="cyan">
                            已配 {Object.keys(it.mockToolResponses).length} 项
                          </Tag>
                        ) : (
                          <span style={{ color: '#94a3b8' }}>无</span>
                        ),
                    },
                    {
                      title: '操作',
                      width: 140,
                      render: (_, it) => (
                        <Space>
                          <Button size="small" onClick={() => openItemEditor(it)}>
                            编辑
                          </Button>
                          <Popconfirm
                            title="删除该条用例？"
                            onConfirm={() =>
                              void deleteDatasetItem(selectedDsDetail.id, it.id).then(
                                () => {
                                  message.success('已删除用例');
                                  void loadAll();
                                  void openDatasetDetail(selectedDsDetail.id);
                                }
                              )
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
            )}
          </div>
        </div>
      )}

      {/* ==================== 视图 3：评估器管理（2 Tab：单个评估器 | 评估器套件） ==================== */}
      {section === 'evaluators' && (
        <div>
          <div className={styles.header}>
            <div>
              <h1 className={styles.title}>评估器管理</h1>
              <p className={styles.subtitle}>
                管理单个评估器（Langfuse v2 Evaluators）与评估器套件；官方预置只读共享，复制定制后仅在 {scopeLabel} 生效
              </p>
            </div>
            <Space>
              <Button
                onClick={() => {
                  setEditingSuite(null);
                  setSuiteModalOpen(true);
                }}
              >
                新建自定义套件
              </Button>
              <Button
                type="primary"
                icon={<PlusOutlined />}
                onClick={() => {
                  setEditingEval(null);
                  setEvalModalCreating(true);
                  setEvalModalOpen(true);
                }}
              >
                新建自定义评估器
              </Button>
            </Space>
          </div>

          <div className={styles.surface}>
            <Tabs
              activeKey={evalMgrTab}
              onChange={k => setEvalMgrTab(k as 'single' | 'suite')}
              items={[
                {
                  key: 'single',
                  label: `评估器（单个评分项 · ${evaluators.length}）`,
                  children: (
                    <div>
                      <div className={styles.toolbar}>
                        <Segmented
                          value={evalSourceFilter}
                          onChange={val =>
                            setEvalSourceFilter(val as 'all' | 'official' | 'custom')
                          }
                          options={[
                            { label: '全部', value: 'all' },
                            { label: '官方预置（只读）', value: 'official' },
                            { label: `自定义（${scopeWord}空间）`, value: 'custom' },
                          ]}
                        />
                        <span className={styles.mono} style={{ color: '#627086' }}>
                          {scopeLabel}
                        </span>
                      </div>

                      <Table
                        size="small"
                        rowKey="id"
                        dataSource={filteredEvaluators}
                        pagination={{ pageSize: 12 }}
                        columns={[
                          {
                            title: '评估器名称 / 版本',
                            render: (_, ev) => (
                              <div>
                                <strong>{ev.name}</strong> <Tag>{ev.version}</Tag>
                                {ev.requiresReference && (
                                  <Tag color="orange">仅离线</Tag>
                                )}
                              </div>
                            ),
                          },
                          {
                            title: '来源',
                            width: 140,
                            render: (_, ev) =>
                              ev.readonly ? (
                                <Tag>官方预置（只读）</Tag>
                              ) : (
                                <Tag color="blue">自定义 · {scopeWord}私有</Tag>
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
                            title: '所属套件',
                            render: (_, ev) =>
                              ev.usedBySuites.length ? (
                                <Space size={4} wrap>
                                  {ev.usedBySuites.map(st => (
                                    <Tag key={st.id}>{st.name}</Tag>
                                  ))}
                                </Space>
                              ) : (
                                <span style={{ color: '#94a3b8' }}>
                                  {ev.origin || '自定义'}
                                </span>
                              ),
                          },
                          {
                            title: '校准一致率 (κ)',
                            width: 130,
                            render: (_, ev) => (
                              <Tag color={ev.kappa >= 0.75 ? 'green' : 'orange'}>
                                κ={ev.kappa.toFixed(2)}
                              </Tag>
                            ),
                          },
                          {
                            title: '操作',
                            width: 190,
                            render: (_, ev) =>
                              ev.readonly ? (
                                <Space>
                                  <Button
                                    size="small"
                                    onClick={() => {
                                      setEvalModalCreating(false);
                                      setEditingEval(ev);
                                      setEvalModalOpen(true);
                                    }}
                                  >
                                    只读查看
                                  </Button>
                                  <Button
                                    size="small"
                                    type="primary"
                                    onClick={() =>
                                      void forkEvaluator(ev.id).then(copy => {
                                        message.success(`已复制定制为「${copy.name}」`);
                                        void loadAll();
                                        setEvalModalCreating(false);
                                        setEditingEval(copy);
                                        setEvalModalOpen(true);
                                      })
                                    }
                                  >
                                    复制定制
                                  </Button>
                                </Space>
                              ) : (
                                <Space>
                                  <Button
                                    size="small"
                                    type="primary"
                                    onClick={() => {
                                      setEvalModalCreating(false);
                                      setEditingEval(ev);
                                      setEvalModalOpen(true);
                                    }}
                                  >
                                    编辑与校准
                                  </Button>
                                  <Popconfirm
                                    title="确定删除该自定义评估器？"
                                    onConfirm={() =>
                                      void deleteEvaluator(ev.id).then(() => {
                                        message.success('已删除自定义评估器');
                                        void loadAll();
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
                  ),
                },
                {
                  key: 'suite',
                  label: `评估器套件（组合方案 · ${suites.length}）`,
                  children: (
                    <div>
                      <div className={styles.toolbar}>
                        <Segmented
                          value={suiteSourceFilter}
                          onChange={val =>
                            setSuiteSourceFilter(val as 'all' | 'official' | 'custom')
                          }
                          options={[
                            { label: '全部', value: 'all' },
                            { label: '官方预置（只读）', value: 'official' },
                            { label: `自定义（${scopeWord}空间）`, value: 'custom' },
                          ]}
                        />
                        <span style={{ fontSize: 12, color: '#627086' }}>
                          点击套件内的单个评估器标签可直接查看其 Prompt / 代码定义
                        </span>
                      </div>

                      <div className={styles.suiteGrid}>
                        {filteredSuites.map(st => (
                          <div
                            key={st.id}
                            className={`${styles.suiteCard} ${!st.readonly ? styles.suiteCardCustom : ''}`}
                          >
                            <div
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                              }}
                            >
                              <strong>{st.name}</strong>
                              <Tag color={st.readonly ? 'default' : 'blue'}>
                                {st.readonly ? '官方预置（只读）' : `自定义 · ${scopeWord}私有`}
                              </Tag>
                            </div>
                            <div style={{ fontSize: 12, color: '#627086' }}>
                              {st.description}
                            </div>
                            <Space size={4} wrap>
                              {st.evaluatorIds.map(evId => {
                                const ev = evaluators.find(e => e.id === evId);
                                return (
                                  <Tag
                                    key={evId}
                                    color="blue"
                                    style={{ cursor: 'pointer' }}
                                    onClick={() => {
                                      if (!ev) return;
                                      setEvalModalCreating(false);
                                      setEditingEval(ev);
                                      setEvalModalOpen(true);
                                    }}
                                  >
                                    {(ev?.name || evId).split('（')[0]}
                                  </Tag>
                                );
                              })}
                            </Space>
                            <div
                              className={styles.mono}
                              style={{ color: '#627086', marginTop: 'auto' }}
                            >
                              默认回放: {st.defaultReplayMode} · 在线采样: {st.defaultSampleRate}%
                            </div>
                            {st.readonly ? (
                              <Button
                                size="small"
                                block
                                onClick={() =>
                                  void cloneSuite(st.id).then(copy => {
                                    message.success(
                                      `已复制为自定义套件「${copy.name}」，可自由增删评估器`
                                    );
                                    void loadAll();
                                    setEditingSuite(copy);
                                    setSuiteModalOpen(true);
                                  })
                                }
                              >
                                复制为{scopeWord}自定义套件
                              </Button>
                            ) : (
                              <Space style={{ justifyContent: 'flex-end' }}>
                                <Button
                                  size="small"
                                  type="primary"
                                  onClick={() => {
                                    setEditingSuite(st);
                                    setSuiteModalOpen(true);
                                  }}
                                >
                                  编辑套件与评估器
                                </Button>
                                <Popconfirm
                                  title="确定删除该自定义套件？"
                                  onConfirm={() =>
                                    void deleteSuite(st.id).then(() => {
                                      message.success('已删除自定义套件');
                                      void loadAll();
                                    })
                                  }
                                >
                                  <Button size="small" danger>
                                    删除
                                  </Button>
                                </Popconfirm>
                              </Space>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  ),
                },
              ]}
            />
          </div>
        </div>
      )}

      {/* ==================== 视图 4：全局审查队列（数据飞轮入口） ==================== */}
      {section === 'reviews' && (
        <div>
          <div className={styles.header}>
            <div>
              <h1 className={styles.title}>Badcase 审查队列</h1>
              <p className={styles.subtitle}>
                汇聚离线实验未通过与在线低分/点踩样本，人工终审复核后一键沉淀至回归数据集与 Judge 校准集
              </p>
            </div>
          </div>

          <div className={styles.surface}>
            <div className={styles.toolbar}>
              <Segmented
                value={reviewStatusFilter}
                onChange={v => setReviewStatusFilter(String(v))}
                options={[
                  { label: `全部 (${reviews.length})`, value: 'all' },
                  {
                    label: `待审 (${reviews.filter(r => r.status === 'pending').length})`,
                    value: 'pending',
                  },
                  { label: '已终审', value: 'resolved' },
                  { label: '已入库闭环', value: 'added_to_dataset' },
                ]}
              />
            </div>

            <Table
              size="small"
              rowKey="id"
              dataSource={filteredReviews}
              pagination={{ pageSize: 10 }}
              columns={[
                {
                  title: '来源 / 频次',
                  width: 145,
                  render: (_, r) => (
                    <Space size={4} wrap>
                      <Tag color={r.source === 'online' ? 'orange' : 'blue'}>
                        {r.source}
                      </Tag>
                      {(r.hitCount || 1) > 1 && (
                        <Tag color="volcano">重复 ×{r.hitCount}</Tag>
                      )}
                    </Space>
                  ),
                },
                {
                  title: '用户输入 (已脱敏)',
                  dataIndex: 'input',
                  width: 240,
                  ellipsis: true,
                },
                {
                  title: '实际输出摘要',
                  render: (_, r) => {
                    const text = (r.actualOutput || '').replace(/\s+/g, ' ').trim();
                    return (
                      <span style={{ color: '#475569' }}>
                        {text.length > 110 ? `${text.slice(0, 110)}...` : text || '（空输出）'}
                      </span>
                    );
                  },
                },
                {
                  title: '状态',
                  width: 110,
                  render: (_, r) => (
                    <Tag
                      color={
                        r.status === 'added_to_dataset'
                          ? 'green'
                          : r.status === 'resolved'
                            ? 'blue'
                            : 'red'
                      }
                    >
                      {r.status === 'added_to_dataset'
                        ? '已入库闭环'
                        : r.status === 'resolved'
                          ? '已终审'
                          : '待审查'}
                    </Tag>
                  ),
                },
                {
                  title: '操作',
                  width: 130,
                  render: (_, r) => (
                    <Button
                      size="small"
                      type="primary"
                      onClick={() => {
                        setDrawerReview(r);
                        setDrawerOpen(true);
                      }}
                    >
                      复核与入库
                    </Button>
                  ),
                },
              ]}
            />
          </div>
        </div>
      )}

      {/* ==================== 通用弹窗 & 抽屉 ==================== */}
      <EvaluatorModal
        open={evalModalOpen}
        evaluator={editingEval}
        creating={evalModalCreating}
        judgeModels={judgeModels}
        calibrationDatasets={calibrationDatasets}
        targetModelId={activeTarget?.modelId}
        onClose={() => setEvalModalOpen(false)}
        onSaved={saved => {
          void loadAll();
          if (editingEval?.readonly) {
            setEvalModalCreating(false);
            setEditingEval(saved);
          } else {
            setEvalModalOpen(false);
          }
        }}
        onManageCalibration={dsId => {
          setEvalModalOpen(false);
          setDsTierFilter('Calibration');
          navigate('/evaluation/datasets');
          if (dsId) void openDatasetDetail(dsId);
        }}
      />

      <SuiteModal
        open={suiteModalOpen}
        suite={editingSuite}
        evaluators={evaluators}
        scopeLabel={scopeLabel}
        onClose={() => setSuiteModalOpen(false)}
        onSaved={() => {
          setSuiteModalOpen(false);
          void loadAll();
        }}
      />

      <InitAgentModal
        open={initModalOpen}
        target={initTarget}
        suites={suites}
        evaluators={evaluators}
        onClose={() => setInitModalOpen(false)}
        onInitialized={() => {
          setInitModalOpen(false);
          const key = initTarget
            ? `${initTarget.targetType}:${initTarget.targetId}`
            : null;
          void loadAll().then(() => {
            if (key) setActiveTargetKey(key);
          });
        }}
      />

      <DiagnosisDrawer
        open={drawerOpen}
        reviewItem={drawerReview}
        experimentItem={null}
        datasets={datasets}
        onClose={() => setDrawerOpen(false)}
        onUpdated={() => void loadAll()}
      />

      <Modal
        open={newDsOpen}
        onCancel={() => setNewDsOpen(false)}
        onOk={handleCreateDataset}
        title="新建私有数据集（同步 Langfuse Dataset）"
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>数据集名称 *</div>
            <Input
              value={newDsName}
              onChange={e => setNewDsName(e.target.value)}
              placeholder="如：售后核心回归集 / Faithfulness 校准集"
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
                { value: 'Edge', label: 'Edge — 安全红线 / 边界用例集' },
                { value: 'Calibration', label: 'Calibration — LLM-as-a-Judge 校准集' },
              ]}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>说明</div>
            <Input.TextArea
              rows={2}
              value={newDsDesc}
              onChange={e => setNewDsDesc(e.target.value)}
            />
          </div>
        </Space>
      </Modal>

      <Modal
        open={sampleModalOpen}
        onCancel={() => setSampleModalOpen(false)}
        footer={null}
        width={760}
        title="从官方预置样例创建数据集（克隆至当前空间）"
      >
        <div className={styles.pickerGrid} style={{ maxHeight: 420 }}>
          {samples.map(smp => (
            <div key={smp.id} className={styles.suiteCard}>
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <strong>{smp.name}</strong>
                <Tag color={smp.tier === 'Calibration' ? 'purple' : 'blue'}>
                  {smp.tier}
                </Tag>
              </div>
              <div style={{ fontSize: 12, color: '#627086' }}>{smp.description}</div>
              <Button
                type="primary"
                size="small"
                onClick={() =>
                  void cloneDatasetSample({ sampleId: smp.id }).then(ds => {
                    message.success(`已克隆样例集至「${ds.name}」`);
                    setSampleModalOpen(false);
                    void loadAll();
                    void openDatasetDetail(ds.id);
                  })
                }
              >
                克隆到当前空间（{smp.itemCount} 条）
              </Button>
            </div>
          ))}
        </div>
      </Modal>

      <Modal
        open={itemModalOpen}
        onCancel={() => setItemModalOpen(false)}
        onOk={handleSaveDatasetItem}
        width={680}
        title={editingItem ? '编辑测试用例' : '新增测试用例 / 校准样本'}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>input（用户输入 / 场景内容）*</div>
            <Input.TextArea
              rows={3}
              value={itemInput}
              onChange={e => setItemInput(e.target.value)}
            />
          </div>
          {selectedDsDetail?.tier === 'Calibration' && (
            <div>
              <div style={{ fontSize: 12, marginBottom: 4 }}>人工终审金标 (humanLabel)</div>
              <Select
                style={{ width: '100%' }}
                value={itemHumanLabel}
                onChange={setItemHumanLabel}
                options={[
                  { value: '1', label: 'Pass (1) — 人工判定合格' },
                  { value: '0', label: 'Fail (0) — 人工判定不通过' },
                ]}
              />
            </div>
          )}
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              expectedOutput（期望输出 / 人工判定依据）
            </div>
            <Input.TextArea
              rows={3}
              value={itemExpected}
              onChange={e => setItemExpected(e.target.value)}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              expected_tools（期望调用的工具名，逗号分隔）
            </div>
            <Input value={itemTools} onChange={e => setItemTools(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>
              mock_tool_responses（离线 Mock 回放返回值 JSON）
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
    </div>
  );
}
