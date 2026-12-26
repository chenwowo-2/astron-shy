import { useCallback, useEffect, useMemo, useState, type ReactElement } from 'react';
import {
  Button,
  Checkbox,
  Divider,
  Input,
  InputNumber,
  Modal,
  Segmented,
  Select,
  Space,
  Spin,
  Tag,
  message,
} from 'antd';
import {
  createCombo,
  createExperiment,
  getDatasetDetail,
  type EvalDataset,
  type EvalDatasetCombo,
  type EvalDatasetItem,
  type EvalEvaluator,
  type EvalExperiment,
  type EvalJudgeModel,
  type EvalTargetItem,
} from '@/services/evaluations';
import styles from '../index.module.scss';

interface Props {
  open: boolean;
  target: EvalTargetItem;
  datasets: EvalDataset[];
  combos: EvalDatasetCombo[];
  evaluators: EvalEvaluator[];
  judgeModels: EvalJudgeModel[];
  experiments: EvalExperiment[];
  defaultEvaluatorIds: string[];
  initialComboId?: string;
  onClose: () => void;
  onCreated: (exp: EvalExperiment) => void;
}

const KIND_TAG: Record<string, string> = {
  benchmark: '基础测试集',
  business: '业务测试集',
  history: '历史回归集',
};

function cleanTier(ev: EvalEvaluator): string {
  const raw = ev.engineLabel || ev.origin || '';
  if (raw.startsWith('L0')) return 'L0 规则';
  if (raw.startsWith('L1')) return 'L1 多步';
  return 'L2 量表';
}

function isEvaluatorApplicable(ev: EvalEvaluator, target: EvalTargetItem): boolean {
  if (ev.source !== 'official') return true;
  if (
    (ev.id === 'ev_official_context_recall' || ev.id === 'ev_official_context_precision') &&
    !target.hasRag
  ) {
    return false;
  }
  if (
    (ev.id === 'ev_official_tool_selection' || ev.id === 'ev_official_tool_schema') &&
    !target.hasTools
  ) {
    return false;
  }
  if (ev.id === 'ev_official_workflow_assertion' && target.targetType !== 'workflow') {
    return false;
  }
  return true;
}

export default function NewExperimentModal({
  open,
  target,
  datasets,
  combos,
  evaluators,
  judgeModels,
  experiments,
  defaultEvaluatorIds,
  initialComboId,
  onClose,
  onCreated,
}: Props): ReactElement {
  const [expName, setExpName] = useState<string>('');
  const [selectedComboId, setSelectedComboId] = useState<string>('');
  const [versionKey, setVersionKey] = useState<string>('draft');
  const [datasetIds, setDatasetIds] = useState<string[]>([]);
  const [judgeModelKey, setJudgeModelKey] = useState<string>('');
  const [baselineId, setBaselineId] = useState<string>('');
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [showAllEvals, setShowAllEvals] = useState(false);
  const [replayMode, setReplayMode] = useState<'mock' | 'readonly_guard' | 'live'>('mock');
  const [saveAsCombo, setSaveAsCombo] = useState(false);
  const [newComboName, setNewComboName] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // Partial case selection state
  const [runScopeMode, setRunScopeMode] = useState<'all' | 'partial' | 'filter'>('all');
  const [loadedCases, setLoadedCases] = useState<Array<EvalDatasetItem & { datasetName: string }>>([]);
  const [loadingCases, setLoadingCases] = useState(false);
  const [pickedItemIds, setPickedItemIds] = useState<string[]>([]);
  const [caseSearch, setCaseSearch] = useState('');
  const [caseFilter, setCaseFilter] = useState<'gold_only' | 'failed_only' | 'all'>('gold_only');
  const [sampleLimit, setSampleLimit] = useState<number>(20);

  const applicableEvaluators = useMemo(
    () => evaluators.filter(ev => isEvaluatorApplicable(ev, target)),
    [evaluators, target]
  );

  const displayedEvaluators = showAllEvals ? evaluators : applicableEvaluators;

  const targetCombos = useMemo(
    () =>
      combos.filter(
        c =>
          c.targetId === null ||
          (c.targetType === target.targetType && c.targetId === target.targetId)
      ),
    [combos, target]
  );

  const recommendedBenchSet = useMemo(
    () => new Set(target.recommendedBenchmarkIds || []),
    [target]
  );

  // Auto-match best evaluators based on chosen datasets + target capability!
  const matchEvaluatorsForDatasets = useCallback(
    (dsIds: string[]) => {
      const applicableSet = new Set(applicableEvaluators.map(e => e.id));
      const matched = new Set<string>();
      if (applicableSet.has('ev_official_base_safety')) {
        matched.add('ev_official_base_safety');
      }
      dsIds.forEach(did => {
        const ds = datasets.find(d => d.id === did);
        if (!ds) return;
        const recs =
          (ds.metadata?.recommendedEvaluators as string[] | undefined) ||
          (ds.metadata?.defaultEvaluators as string[] | undefined) ||
          [];
        recs.forEach(eid => {
          if (applicableSet.has(eid)) matched.add(eid);
        });
        if (ds.datasetKind === 'history') {
          ['ev_official_pairwise_regression', 'ev_official_relevance', 'ev_official_faithfulness'].forEach(
            eid => {
              if (applicableSet.has(eid)) matched.add(eid);
            }
          );
        } else if (ds.datasetKind === 'business') {
          ['ev_official_relevance', 'ev_official_faithfulness', 'ev_official_correctness'].forEach(
            eid => {
              if (applicableSet.has(eid)) matched.add(eid);
            }
          );
        }
      });
      if (matched.size <= 1) {
        defaultEvaluatorIds.forEach(eid => {
          if (applicableSet.has(eid)) matched.add(eid);
        });
      }
      return Array.from(matched);
    },
    [datasets, applicableEvaluators, defaultEvaluatorIds]
  );

  const groupedDatasetOptions = useMemo(() => {
    const appSpecific = datasets.filter(
      d =>
        d.source !== 'official' &&
        d.targetType === target.targetType &&
        d.targetId === target.targetId
    );
    const sharedCustom = datasets.filter(
      d => d.source !== 'official' && d.targetId === null
    );
    const baseSets = datasets.filter(d => d.source === 'official');
    const groups: Array<{
      label: string;
      options: Array<{ value: string; label: string }>;
    }> = [];
    if (appSpecific.length) {
      groups.push({
        label: '本应用专属（业务测试集 & 历史回归集）',
        options: appSpecific.map(d => ({
          value: d.id,
          label: `${d.name} [${KIND_TAG[d.datasetKind] || d.datasetKind} · ${d.itemCount} 条]`,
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
        options: baseSets
          .slice()
          .sort((a, b) => {
            const ra = recommendedBenchSet.has(a.id) ? 0 : 1;
            const rb = recommendedBenchSet.has(b.id) ? 0 : 1;
            return ra - rb;
          })
          .map(d => ({
            value: d.id,
            label: `${recommendedBenchSet.has(d.id) ? '★ 推荐 · ' : ''}${d.name} (${d.itemCount} 条)`,
          })),
      });
    }
    return groups;
  }, [datasets, target, recommendedBenchSet]);

  // Load items when user switches to 'partial' exact-picker mode
  useEffect(() => {
    if (!open || runScopeMode !== 'partial' || datasetIds.length === 0) {
      return;
    }
    let cancelled = false;
    setLoadingCases(true);
    void Promise.all(datasetIds.map(id => getDatasetDetail(id)))
      .then(details => {
        if (cancelled) return;
        const merged: Array<EvalDatasetItem & { datasetName: string }> = [];
        details.forEach(d => {
          (d.items || []).forEach(it => {
            merged.push({ ...it, datasetName: d.name });
          });
        });
        setLoadedCases(merged);
        setPickedItemIds(prev => {
          const valid = prev.filter(id => merged.some(m => m.id === id));
          return valid.length > 0 ? valid : merged.slice(0, Math.min(10, merged.length)).map(m => m.id);
        });
      })
      .finally(() => {
        if (!cancelled) setLoadingCases(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, runScopeMode, datasetIds]);

  const applyCombo = (comboId: string) => {
    setSelectedComboId(comboId);
    const cb = targetCombos.find(c => c.id === comboId);
    if (!cb) return;
    setDatasetIds(cb.datasetIds || []);
    if (cb.evaluatorIds?.length) {
      setEvalIds(cb.evaluatorIds);
    } else {
      setEvalIds(matchEvaluatorsForDatasets(cb.datasetIds || []));
    }
    if (cb.toolReplayMode) {
      setReplayMode(cb.toolReplayMode);
    }
  };

  useEffect(() => {
    if (!open) return;
    setExpName('');
    setVersionKey('draft');
    setBaselineId(experiments[0]?.id || '');
    setJudgeModelKey(
      judgeModels[0] ? `${judgeModels[0].source}:${judgeModels[0].id}` : ''
    );
    setShowAllEvals(false);
    setSaveAsCombo(false);
    setNewComboName('');
    setRunScopeMode('all');
    setCaseSearch('');
    setPickedItemIds([]);

    const initCombo =
      (initialComboId && targetCombos.find(c => c.id === initialComboId)) ||
      targetCombos.find(c => c.isDefault);
    if (initCombo) {
      setSelectedComboId(initCombo.id);
      setDatasetIds(initCombo.datasetIds || []);
      setEvalIds(
        initCombo.evaluatorIds?.length
          ? initCombo.evaluatorIds
          : matchEvaluatorsForDatasets(initCombo.datasetIds || [])
      );
      setReplayMode(initCombo.toolReplayMode || target.replayMode || 'mock');
      return;
    }

    setSelectedComboId('');
    const appSpecificIds = datasets
      .filter(
        d =>
          d.source !== 'official' &&
          d.targetType === target.targetType &&
          d.targetId === target.targetId &&
          d.itemCount > 0
      )
      .map(d => d.id);
    const recIds = (target.recommendedBenchmarkIds || []).filter(id =>
      datasets.some(d => d.id === id)
    );
    const initialDs =
      appSpecificIds.length > 0
        ? [...appSpecificIds.slice(0, 2), ...recIds.slice(0, 1)]
        : recIds.slice(0, 2);
    const resolvedDs = initialDs.length ? initialDs : datasets[0] ? [datasets[0].id] : [];
    setDatasetIds(resolvedDs);
    setEvalIds(matchEvaluatorsForDatasets(resolvedDs));
    setReplayMode(target.replayMode || (target.hasTools ? 'mock' : 'live'));
  }, [
    open,
    target,
    datasets,
    targetCombos,
    initialComboId,
    experiments,
    matchEvaluatorsForDatasets,
    judgeModels,
  ]);

  const selectedModelObj = useMemo(() => {
    const [src, id] = judgeModelKey.split(':');
    return judgeModels.find(
      m => String(m.source) === src && String(m.id) === id
    );
  }, [judgeModelKey, judgeModels]);

  const totalSelectedItems = useMemo(() => {
    const map = new Map(datasets.map(d => [d.id, d.itemCount]));
    return datasetIds.reduce((sum, id) => sum + (map.get(id) || 0), 0);
  }, [datasets, datasetIds]);

  const filteredPickerCases = useMemo(() => {
    const q = caseSearch.trim().toLowerCase();
    if (!q) return loadedCases;
    return loadedCases.filter(
      c =>
        c.input.toLowerCase().includes(q) ||
        c.datasetName.toLowerCase().includes(q)
    );
  }, [loadedCases, caseSearch]);

  const handleOk = async () => {
    if (datasetIds.length === 0) {
      message.warning('请至少选择 1 个数据集');
      return;
    }
    if (evalIds.length === 0) {
      message.warning('请至少勾选 1 个评测器');
      return;
    }
    if (runScopeMode === 'partial' && pickedItemIds.length === 0) {
      message.warning('请至少勾选 1 条测试用例');
      return;
    }
    const verObj = target.versions.find(
      v => (v.id === null ? 'draft' : String(v.id)) === versionKey
    );
    setSubmitting(true);
    try {
      let comboIdToUse = selectedComboId;
      if (saveAsCombo && newComboName.trim()) {
        const createdCb = await createCombo({
          name: newComboName.trim(),
          targetType: target.targetType,
          targetId: target.targetId,
          datasetIds,
          evaluatorIds: evalIds,
          toolReplayMode: replayMode,
          gatePassRate: target.gatePassRate,
          gateSafety100: target.gateSafety100,
        });
        comboIdToUse = createdCb.id;
      }
      const created = await createExperiment({
        name: expName.trim() || undefined,
        targetType: target.targetType,
        targetId: target.targetId,
        targetVersionId: verObj?.id ?? null,
        targetVersionLabel: verObj?.label || 'Draft',
        comboId: comboIdToUse || undefined,
        datasetIds,
        datasetItemIds: runScopeMode === 'partial' ? pickedItemIds : undefined,
        caseFilter: runScopeMode === 'filter' ? caseFilter : 'all',
        sampleLimit: runScopeMode === 'filter' ? sampleLimit : undefined,
        judgeModelId: selectedModelObj?.id ?? null,
        judgeModelSource: selectedModelObj?.source ?? 0,
        judgeModelName: selectedModelObj?.name ?? '',
        baselineExperimentId: baselineId,
        evaluatorIds: evalIds,
        toolReplayMode: replayMode,
      });
      message.success(
        runScopeMode === 'all' ? '已启动全量门禁测评' : '已启动定向部分抽测'
      );
      onCreated(created);
    } finally {
      setSubmitting(false);
    }
  };

  const okLabel =
    runScopeMode === 'partial'
      ? `启动定向抽测 (${pickedItemIds.length} 条)`
      : runScopeMode === 'filter'
        ? `启动条件抽测 (最多 ${sampleLimit} 条)`
        : `启动门禁测评 (${totalSelectedItems} 条)`;

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={handleOk}
      confirmLoading={submitting}
      okText={okLabel}
      width={780}
      title={`新建门禁测评 · ${target.name}`}
    >
      <Space direction="vertical" size={14} style={{ width: '100%' }}>
        <div className={styles.grid2} style={{ marginBottom: 0 }}>
          <div>
            <div className={styles.fieldLabel}>快捷选用测试组合（可选）</div>
            <Select
              style={{ width: '100%' }}
              allowClear
              value={selectedComboId || undefined}
              placeholder="选择已保存组合，或在下方自由混搭"
              onChange={val => (val ? applyCombo(val) : setSelectedComboId(''))}
              options={targetCombos.map(c => ({
                value: c.id,
                label: `${c.isDefault ? '★ ' : ''}${c.name}（${c.totalItems} 条）`,
              }))}
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>任务名称（选填）</div>
            <Input
              value={expName}
              onChange={e => setExpName(e.target.value)}
              placeholder="留空自动按序号命名，例如：发版前门禁回归"
            />
          </div>
        </div>

        <div className={styles.grid2} style={{ marginBottom: 0 }}>
          <div>
            <div className={styles.fieldLabel}>被测版本</div>
            <Select
              style={{ width: '100%' }}
              value={versionKey}
              onChange={setVersionKey}
              options={target.versions.map(v => ({
                value: v.id === null ? 'draft' : String(v.id),
                label: v.id === null ? '当前草稿' : v.label,
              }))}
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>裁判模型</div>
            <Select
              style={{ width: '100%' }}
              value={judgeModelKey || undefined}
              placeholder="选择评分模型"
              onChange={setJudgeModelKey}
              options={judgeModels.map(m => ({
                value: `${m.source}:${m.id}`,
                label: m.label,
              }))}
            />
          </div>
        </div>

        <div>
          <div className={styles.fieldLabel}>
            选择数据集（选完自动匹配最佳评测器 · 支持基础集 + 业务集 + 历史回归集混搭）
          </div>
          <Select
            mode="multiple"
            style={{ width: '100%' }}
            value={datasetIds}
            placeholder="选择一个或多个数据集"
            onChange={vals => {
              setSelectedComboId('');
              setDatasetIds(vals);
              setEvalIds(matchEvaluatorsForDatasets(vals));
            }}
            options={groupedDatasetOptions}
          />
        </div>

        {/* Run Scope Switcher: All / Partial Exact Picker / Conditional Sample */}
        <div>
          <div className={styles.fieldLabel}>运行范围</div>
          <Segmented
            value={runScopeMode}
            onChange={v => setRunScopeMode(v as 'all' | 'partial' | 'filter')}
            options={[
              { label: `全量门禁 (${totalSelectedItems} 条)`, value: 'all' },
              {
                label: `精确勾选部分用例${pickedItemIds.length ? ` (${pickedItemIds.length})` : ''}`,
                value: 'partial',
              },
              { label: '按条件 / 条数抽跑', value: 'filter' },
            ]}
          />

          {runScopeMode === 'partial' && (
            <div
              style={{
                marginTop: 10,
                border: '1px solid #dfe6f1',
                borderRadius: 10,
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  padding: '8px 12px',
                  background: '#f8fafd',
                  borderBottom: '1px solid #edf1f7',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                }}
              >
                <Input.Search
                  size="small"
                  style={{ width: 260 }}
                  placeholder="搜索用例内容"
                  allowClear
                  value={caseSearch}
                  onChange={e => setCaseSearch(e.target.value)}
                />
                <Space size={8}>
                  <Button
                    size="small"
                    type="link"
                    onClick={() =>
                      setPickedItemIds(filteredPickerCases.map(c => c.id))
                    }
                  >
                    全选当前
                  </Button>
                  <Button
                    size="small"
                    type="link"
                    onClick={() => setPickedItemIds([])}
                  >
                    清空
                  </Button>
                  <span className={styles.mutedText} style={{ fontSize: 12 }}>
                    已选 {pickedItemIds.length} / {loadedCases.length}
                  </span>
                </Space>
              </div>
              <div style={{ maxHeight: 200, overflowY: 'auto', padding: '6px 12px' }}>
                {loadingCases ? (
                  <div style={{ padding: 20, textAlign: 'center' }}>
                    <Spin size="small" />
                  </div>
                ) : (
                  <Checkbox.Group
                    value={pickedItemIds}
                    onChange={vals => setPickedItemIds(vals as string[])}
                    style={{ display: 'flex', flexDirection: 'column', gap: 6 }}
                  >
                    {filteredPickerCases.map(c => (
                      <Checkbox key={c.id} value={c.id}>
                        <span style={{ fontSize: 12.5 }}>
                          {c.input.length > 72 ? `${c.input.slice(0, 72)}…` : c.input}
                        </span>{' '}
                        <Tag style={{ fontSize: 11 }}>{c.datasetName}</Tag>
                        {c.pinned && (
                          <Tag color="blue" style={{ fontSize: 11 }}>
                            金标
                          </Tag>
                        )}
                      </Checkbox>
                    ))}
                  </Checkbox.Group>
                )}
              </div>
            </div>
          )}

          {runScopeMode === 'filter' && (
            <div
              className={styles.grid2}
              style={{
                marginTop: 10,
                marginBottom: 0,
                padding: 12,
                background: '#f8fafd',
                border: '1px solid #dfe6f1',
                borderRadius: 10,
              }}
            >
              <div>
                <div className={styles.fieldLabel}>筛选条件</div>
                <Select
                  style={{ width: '100%' }}
                  value={caseFilter}
                  onChange={v => setCaseFilter(v as 'gold_only' | 'failed_only' | 'all')}
                  options={[
                    { value: 'gold_only', label: '仅跑已锁定金标用例' },
                    { value: 'failed_only', label: '仅跑历史异常 / 低分用例' },
                    { value: 'all', label: '全部用例按条数抽跑' },
                  ]}
                />
              </div>
              <div>
                <div className={styles.fieldLabel}>抽跑条数上限</div>
                <InputNumber
                  style={{ width: '100%' }}
                  min={1}
                  max={200}
                  value={sampleLimit}
                  onChange={v => setSampleLimit(Number(v || 20))}
                />
              </div>
            </div>
          )}
        </div>

        <div className={styles.grid2} style={{ marginBottom: 0 }}>
          <div>
            <div className={styles.fieldLabel}>对比基线（可选）</div>
            <Select
              style={{ width: '100%' }}
              allowClear
              value={baselineId || undefined}
              placeholder="不对比"
              onChange={val => setBaselineId(val || '')}
              options={experiments.map((exp, idx) => ({
                value: exp.id,
                label: `门禁 #${experiments.length - idx} · ${
                  !exp.targetVersionLabel || exp.targetVersionLabel.startsWith('Draft')
                    ? '当前草稿'
                    : exp.targetVersionLabel
                } (${exp.passRate}%)`,
              }))}
            />
          </div>
          <div>
            <div className={styles.fieldLabel}>工具执行方式</div>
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
        </div>

        <div>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginBottom: 8,
            }}
          >
            <span className={styles.fieldLabel} style={{ marginBottom: 0 }}>
              配套评测器（已按所选数据集自动匹配，可微调）
            </span>
            {evaluators.length > applicableEvaluators.length && (
              <Button
                type="link"
                size="small"
                onClick={() => setShowAllEvals(v => !v)}
              >
                {showAllEvals ? '仅显示适用评测器' : `显示全部 (${evaluators.length})`}
              </Button>
            )}
          </div>
          <Checkbox.Group
            value={evalIds}
            onChange={vals => setEvalIds(vals as string[])}
            style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}
          >
            {displayedEvaluators.map(ev => (
              <Checkbox key={ev.id} value={ev.id}>
                <span>{ev.name}</span>{' '}
                <Tag color={ev.evalType === 'code' ? 'green' : 'blue'}>
                  {cleanTier(ev)}
                </Tag>
              </Checkbox>
            ))}
          </Checkbox.Group>
        </div>

        <Divider style={{ margin: '4px 0' }} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <Checkbox checked={saveAsCombo} onChange={e => setSaveAsCombo(e.target.checked)}>
            将本次搭配同步保存为「测试组合」（将在「资源 → 评测集」中展示）
          </Checkbox>
          {saveAsCombo && (
            <Input
              size="small"
              style={{ width: 240 }}
              value={newComboName}
              onChange={e => setNewComboName(e.target.value)}
              placeholder="输入组合名称"
            />
          )}
        </div>
      </Space>
    </Modal>
  );
}
